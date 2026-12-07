#!/usr/bin/env python3
"""Create RBAC tenants and populate them with groups, roles and users."""

# Basic setup for subsequent code
import argparse
import datetime
import logging
import os.path
import random
import sys
import time
import uuid

import psycopg2
import requests
import urllib3

import opl.args
import opl.db
import opl.gen
import opl.rbac_utils
import opl.skelet

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


APPLICATIONS = []
PERMISSIONS = []

ERRORS_COUNTER = 0


def _get_user():
    return "user-" + str(uuid.uuid4())


def _get_access():
    return random.choice(PERMISSIONS)


def _get_group():
    name = "group-" + str(uuid.uuid4())
    return {
        "name": name,
        "description": f"Test group {name}",
        "admin_default": False,
    }


def _get_role():
    name = "role-" + str(uuid.uuid4())
    return {
        "name": name,
        "description": f"Test role {name}",
        "admin_default": False,
        "access": [
            {
                "permission": _get_access(),
                "resourceDefinitions": [],
            },
        ],
    }


def _run_request(func, *args, **kwargs):
    global ERRORS_COUNTER  # pylint: disable=global-statement
    max_attempts = 30
    sleep = 10
    attempt = 0
    while True:
        response = func(*args, **kwargs)
        try:
            _check_response(response)
        except requests.exceptions.HTTPError:
            if attempt <= max_attempts:
                logging.warning(
                    "Waiting to try again, attempt %s of %s", attempt, max_attempts
                )
                time.sleep(sleep)
                attempt += 1
                ERRORS_COUNTER += 1
                continue
            raise
        return response


def _check_response(response):
    if not response.ok:
        logging.error("Request failed with %s", response.content)
    response.raise_for_status()


def load_apps_and_perms(
    url_base, x_rh_identity, application=[]
):  # pylint: disable=dangerous-default-value
    """Load applications and permissions from the RBAC API."""
    global APPLICATIONS  # pylint: disable=global-statement

    url = f"{url_base}/permissions/"
    headers = {
        "X-RH-IDENTITY": x_rh_identity,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    params = {
        "limit": 1000,
    }
    logging.info(
        "Loading applications and permissions with identity header %s", x_rh_identity
    )
    r = _run_request(requests.get, url, params=params, headers=headers, verify=False)

    for i in r.json()["data"]:
        if i["application"] in application:
            PERMISSIONS.append(i["permission"])

    APPLICATIONS = application.copy()
    assert len(PERMISSIONS) > 0
    assert len(APPLICATIONS) > 0


def create_tenant(url_base, x_rh_identity):
    """Create a new tenant (account) in RBAC."""
    # Because we are behind 3Scale => we are authenticated and every request
    # with unknown account will create new tenant for it
    url = f"{url_base}/roles/"
    headers = {
        "X-RH-IDENTITY": x_rh_identity,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    logging.info("Creating tenant with identity header %s", x_rh_identity)
    _run_request(requests.get, url, headers=headers, verify=False)


def create_group(url_base, x_rh_identity):
    """Create a new group in RBAC."""
    url = f"{url_base}/groups/"
    headers = {
        "X-RH-IDENTITY": x_rh_identity,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    data = _get_group()
    logging.info("Creating group name = %s", data["name"])
    response = _run_request(
        requests.post, url, headers=headers, verify=False, json=data
    )
    return response.json()["uuid"]


def create_role(url_base, x_rh_identity):
    """Create a new role in RBAC."""
    url = f"{url_base}/roles/"
    headers = {
        "X-RH-IDENTITY": x_rh_identity,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    data = _get_role()
    logging.info("Creating role name = %s", data["name"])
    response = _run_request(
        requests.post, url, headers=headers, verify=False, json=data
    )
    return response.json()["uuid"]


def add_roles_to_group(url_base, x_rh_identity, role_list, group_uuid):
    """Add given roles to a group in RBAC."""
    url = f"{url_base}/groups/{group_uuid}/roles/"
    headers = {
        "X-RH-IDENTITY": x_rh_identity,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }
    data = {"roles": role_list}
    logging.info("Adding roles = %s to group = %s", role_list, group_uuid)
    _run_request(requests.post, url, headers=headers, verify=False, json=data)


def get_tenant(cursor, account):
    """Resolve tenant row for an account.

    Older RBAC versions named tenants 'acctNNNNNNN', newer ones 'orgNNNNNNN',
    so match any of the known formats and fail loudly when nothing is found
    instead of inserting a NULL tenant_id. Ambiguous matches (more than one
    tenant for the same account) are an error as well.
    """
    cursor.execute(
        "SELECT id, tenant_name FROM public.api_tenant "
        "WHERE tenant_name IN (%s, %s, %s)",
        (f"acct{account}", f"org{account}", account),
    )
    rows = cursor.fetchall()
    if not rows:
        raise RuntimeError(
            f"Tenant for account {account} not found in public.api_tenant - "
            "was it actually created by create_tenant()?"
        )
    if len(rows) > 1:
        raise RuntimeError(
            f"Multiple tenants found in public.api_tenant for account {account}: "
            f"{[row[1] for row in rows]}"
        )
    return rows[0]


def create_principal(cursor, tenant_id, tenant_name, principal_user_id=None):
    """Create a user (principal) in the DB for the given tenant.

    principal_user_id: identity.user.user_id value (RBAC v2 / Kessel needs
    it non-null and matching the x-rh-identity header). Defaults to a fresh
    uuid4, keeping the v1-only path working.
    """
    user_uuid = str(uuid.uuid4())
    user_name = "user-" + user_uuid
    user_type = "user"
    if principal_user_id is None:
        principal_user_id = opl.gen.gen_uuid()
    logging.info(
        "Creating principal username = %s (user_id = %s) in tenant %s",
        user_name,
        principal_user_id,
        tenant_name,
    )
    cursor.execute(
        "INSERT INTO public.management_principal (uuid, username, tenant_id, type, user_id) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (user_uuid, user_name, tenant_id, user_type, principal_user_id),
    )
    principal_db_id = cursor.fetchone()[0]
    return user_name, principal_user_id, principal_db_id


def add_principal_to_group(cursor, user_id, group_uuid):
    """Add a user to a group in the DB."""
    logging.info("Adding principal %s to group %s", user_id, group_uuid)
    cursor.execute(
        "SELECT id FROM public.management_group WHERE uuid = %s", (group_uuid,)
    )
    group_id = cursor.fetchone()[0]
    cursor.execute(
        "INSERT INTO public.management_group_principals (group_id, principal_id) VALUES (%s, %s)",
        (group_id, user_id),
    )


def doit(rbac_test_data, args, status_data):
    """Create tenants and populate them per the RBAC test data."""
    url_base = f"{args.rbac_host}{args.rbac_url_suffix}"

    tenant_counter = 0
    group_counter = 0
    role_counter = 0
    principal_counter = 0

    population_start = datetime.datetime.utcnow().replace(tzinfo=datetime.timezone.utc)

    for _ in range(args.tenants_number):
        # Create identity header for this tenant
        account = opl.gen.gen_account()
        user = _get_user()
        # Tenant-admin identity gets a user_id too, so the middleware
        # auto-provisioned admin principal is created with a matching
        # management_principal.user_id (no BOP/IT fallback for v2 checks).
        admin_user_id = opl.gen.gen_uuid()
        logging.info(
            "Creating tenant account = %s and user = %s (user_id = %s)",
            account,
            user,
            admin_user_id,
        )
        x_rh_identity = opl.gen.get_auth_header(
            account, user, account, user_id=admin_user_id
        )

        # Load applications and permissions to work with
        if tenant_counter == 0:
            load_apps_and_perms(url_base, x_rh_identity, args.application)

        # Create tenant   POST /roles/
        create_tenant(url_base, x_rh_identity)

        # Add new tenant to test data
        rbac_test_data.add_account(account, [], APPLICATIONS)

        tenant_counter += 1
        principal_counter += 1

        # Create groups   POST /groups/
        group_list = []
        for _ in range(args.groups_number):
            group_uuid = create_group(url_base, x_rh_identity)
            group_list.append(group_uuid)

            group_counter += 1

            # Create roles   POST /roles/
            role_list = []
            for _ in range(args.roles_number):
                role_uuid = create_role(url_base, x_rh_identity)
                role_list.append(role_uuid)

                role_counter += 1

            # Add roles to the group   POST /groups/{group_uuid}/roles
            add_roles_to_group(url_base, x_rh_identity, role_list, group_uuid)

        rbac_db_conf = {
            "host": args.rbac_db_host,
            "port": args.rbac_db_port,
            "database": args.rbac_db_name,
            "user": args.rbac_db_user,
            "password": args.rbac_db_pass,
        }
        logging.info("Connecting to DB: %s", rbac_db_conf)
        connection = psycopg2.connect(**rbac_db_conf)
        cursor = connection.cursor()
        tenant_id, tenant_schema = get_tenant(cursor, account)
        logging.info("Using tenant schema %s", tenant_schema)
        cursor.execute(f'SET search_path TO "{tenant_schema}"')

        # Create users   (via SQL for now because of https://projects.engineering.redhat.com/browse/RHIOPS-557)
        for _ in range(args.principals_number):
            user_name, principal_user_id, principal_db_id = create_principal(
                cursor, tenant_id, tenant_schema
            )
            for group_uuid in group_list:
                add_principal_to_group(cursor, principal_db_id, group_uuid)

            # Add new user to test data   (via SQL for now because of https://projects.engineering.redhat.com/browse/RHIOPS-557)
            rbac_test_data.add_account(
                account,
                [{"username": user_name, "user_id": principal_user_id}],
                [],
            )

            principal_counter += 1

        connection.commit()

    # TODO: Create ticket to e2e-deploy about development: false for perf env

    population_end = datetime.datetime.utcnow().replace(tzinfo=datetime.timezone.utc)

    # rbac_test_data.save()

    print(
        f"DB population finished in {(population_end - population_start).total_seconds()} seconds"
    )
    print(f"Tenants created: {tenant_counter}")
    print(f"Groups created: {group_counter}")
    print(f"Roles created: {role_counter}")
    print(f"Principals created: {principal_counter}")
    print(f"Errors encountered: {ERRORS_COUNTER}")

    status_data.set("parameters.test.data_created.end", population_end)
    status_data.set("parameters.test.data_created.start", population_start)
    status_data.set("parameters.test.data_created.tenant_counter", tenant_counter)
    status_data.set("parameters.test.data_created.group_counter", group_counter)
    status_data.set("parameters.test.data_created.role_counter", role_counter)
    status_data.set("parameters.test.data_created.principal_counter", principal_counter)
    status_data.set("parameters.test.data_created.errors_counter", ERRORS_COUNTER)

    return rbac_test_data


def main():
    """CLI entry point for the rbac_populate tool."""
    parser = argparse.ArgumentParser(
        description="Create bunch of RBAC tenants and populate them",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    parser.add_argument(
        "--application",
        type=list,
        default=["inventory", "advisor"],
        help="application permissions to be considered",
    )

    parser.add_argument(
        "--tenants-number", type=int, default=1, help="Number of tenants to create"
    )

    parser.add_argument(
        "--groups-number",
        type=int,
        default=0,
        help="Number of groups per tenants to create",
    )

    parser.add_argument(
        "--roles-number",
        type=int,
        default=0,
        help="Number of roles per group to create",
    )

    parser.add_argument(
        "--principals-number",
        type=int,
        default=0,
        help="Number of principals per tenant to create. Will be member of all created groups",
    )

    parser.add_argument(
        "--test-data-file",
        default="/tmp/rbac-test-data.json",
        help="File where to add test data created here",
    )

    parser.add_argument(
        "--rbac-url-suffix",
        dest="rbac_url_suffix",
        default=os.getenv("RBAC_URL_SUFFIX", "/api/rbac/v1"),
        help="RBAC host URL suffix (also use env variable RBAC_URL_SUFFIX)",
    )

    parser.add_argument(
        "--rbac-host",
        dest="rbac_host",
        default=os.getenv("RBAC_HOST", "http://rbac.qa.svc:8080"),
        help="RBAC host to test (also use env variable RBAC_HOST)",
    )
    opl.args.add_rbac_db_opts(parser)
    with opl.skelet.test_setup(parser) as (args, status_data):
        rbac_test_data = opl.rbac_utils.RbacTestData(args.test_data_file)
        return doit(rbac_test_data, args, status_data)


if __name__ == "__main__":
    sys.exit(main())
