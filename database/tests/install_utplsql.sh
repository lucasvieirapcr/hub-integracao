#!/usr/bin/env bash
# Instala o utPLSQL no esquema UT3. O fonte é copiado para /tmp/utPLSQL por `make utplsql`.
set -euo pipefail

: "${UT3_PASSWORD:?defina UT3_PASSWORD no .env}"
PDB="${ORACLE_PDB:-FREEPDB1}"
SRC=/tmp/utPLSQL/source

installed=$(sqlplus -s -L / as sysdba <<SQL
whenever sqlerror exit failure
set heading off feedback off pagesize 0
alter session set container = ${PDB};
select count(*) from dba_users where username = 'UT3';
exit
SQL
)
# Os scripts do utPLSQL gravam arquivos temporários ao lado dos fontes.
# O diretório copiado pelo Docker pertence ao root.
work_dir=$(mktemp -d)
trap 'rm -rf -- "$work_dir"' EXIT
cp -R "$SRC/." "$work_dir/"
cd "$work_dir"

if [[ "$(echo "$installed" | tr -d '[:space:]')" == "1" ]]; then
    sqlplus -s -L / as sysdba <<SQL
whenever sqlerror exit failure
alter session set container = ${PDB};
@create_synonyms_and_grants_for_public.sql ut3
exit
SQL
    echo "Permissões e sinônimos do utPLSQL atualizados."
    exit 0
fi

sqlplus -s -L / as sysdba <<SQL
whenever sqlerror exit failure
alter session set container = ${PDB};
@install_headless.sql ut3 "${UT3_PASSWORD}" users
exit
SQL
echo "utPLSQL instalado."
