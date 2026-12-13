#!/bin/bash
# Sourced by the MySQL entrypoint once, when the volume is initialised (so the file must not be executable).
# - A separate database for the test suites.
# - The admin panel's user owns the schema: it runs the migrations, and a migration grants the engine its rights.
# - The engine's user starts with no rights at all (docs/contract.md lists what it gets).
# In grants "_" is a wildcard, so it is escaped: the entrypoint grants the same way, and the exact name must match.
docker_process_sql --database=mysql <<-SQL
    CREATE DATABASE IF NOT EXISTS \`${DB_TEST_DATABASE}\`;
    GRANT ALL PRIVILEGES ON \`${MYSQL_DATABASE//_/\\_}\`.* TO '${MYSQL_USER}'@'%' WITH GRANT OPTION;
    GRANT ALL PRIVILEGES ON \`${DB_TEST_DATABASE//_/\\_}\`.* TO '${MYSQL_USER}'@'%' WITH GRANT OPTION;
    CREATE USER IF NOT EXISTS '${ENGINE_DB_USERNAME}'@'%' IDENTIFIED BY '${ENGINE_DB_PASSWORD}';
SQL
