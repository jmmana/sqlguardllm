"""Functions denied by default.

Entries are lowercase. ``package.*`` denies every function of a
package, and ``prefix*`` every name that starts so. Functions that read
files, call the network, sleep, run commands, execute SQL passed as a string, or change server
state are denied. Contributions welcome: add the function with a corpus case that rejects it.
"""

from __future__ import annotations

# Denied in every dialect: these names are dangerous wherever they exist.
COMMON: frozenset[str] = frozenset(
    {
        "pg_sleep",
        "sleep",
        "benchmark",
        "load_file",
        "pg_read_file",
        "pg_read_binary_file",
        "pg_ls_dir",
        "xp_cmdshell",
        "openrowset",
        "opendatasource",
        "openquery",
        "dblink",
        "dblink_exec",
        "load_extension",
        "readfile",
        "writefile",
        "lo_import",
        "lo_export",
        "utl_http.*",
        "utl_file.*",
        "dbms_pipe.*",
    }
)

# Oracle's supplied packages, by their prefix, and the functions of them that only compute.
ORACLE_FAMILIES: frozenset[str] = frozenset({"dbms_*", "utl_*"})
ORACLE_HARMLESS: frozenset[str] = frozenset(
    {
        "dbms_assert.*",
        "dbms_crypto.hash",
        "dbms_lob.compare",
        "dbms_lob.getlength",
        "dbms_lob.instr",
        "dbms_lob.substr",
        "dbms_random.*",
        "dbms_rowid.*",
        "utl_encode.*",
        "utl_i18n.*",
        "utl_match.*",
        "utl_raw.*",
        "utl_url.*",
    }
)

BY_DIALECT: dict[str, frozenset[str]] = {
    # Reviewed against pg_proc of PostgreSQL 17 with its bundled extensions.
    "postgres": frozenset(
        {
            # The source of views, functions and other objects, and their names by number
            "pg_get_viewdef",
            "pg_get_functiondef",
            "pg_get_function_sqlbody",
            "pg_get_ruledef",
            "pg_get_triggerdef",
            "pg_get_indexdef",
            "pg_get_constraintdef",
            "pg_get_partkeydef",
            "pg_get_statisticsobjdef",
            "col_description",
            "obj_description",
            "pg_describe_object",
            "pg_identify_object",
            # Server files, their names and what the configuration files say.
            "pg_stat_file",
            "pg_ls_logdir",
            "pg_ls_waldir",
            "pg_ls_tmpdir",
            "pg_ls_archive_statusdir",
            "pg_ls_logicalmapdir",
            "pg_ls_logicalsnapdir",
            "pg_ls_replslotdir",
            "pg_ls_summariesdir",
            "pg_current_logfile",
            "pg_hba_file_rules",
            "pg_ident_file_mappings",
            "pg_show_all_file_settings",
            # Large objects: data outside every table, and writes from a SELECT.
            "lo_get",
            "lo_unlink",
            "lo_creat",
            "lo_create",
            "lo_from_bytea",
            "lo_open",
            "lo_put",
            "lo_truncate",
            "lo_truncate64",
            "loread",
            "lowrite",
            # Sleep.
            "pg_sleep_for",
            "pg_sleep_until",
            # Other sessions and the server's state.
            "pg_terminate_backend",
            "pg_cancel_backend",
            "pg_reload_conf",
            "pg_rotate_logfile",
            "pg_log_backend_memory_contexts",
            "pg_log_standby_snapshot",
            "pg_notify",
            "pg_export_snapshot",
            "pg_import_system_collations",
            "pg_stat_reset",
            "pg_stat_reset_shared",
            "pg_stat_reset_slru",
            "pg_stat_reset_replication_slot",
            "pg_stat_reset_single_function_counters",
            "pg_stat_reset_single_table_counters",
            "pg_stat_reset_subscription_stats",
            "pg_stat_statements_reset",
            "set_config",
            "nextval",
            "setval",
            "pg_advisory_lock",
            "pg_advisory_lock_shared",
            "pg_advisory_xact_lock",
            "pg_advisory_xact_lock_shared",
            "pg_try_advisory_lock",
            "pg_try_advisory_lock_shared",
            "pg_try_advisory_xact_lock",
            "pg_try_advisory_xact_lock_shared",
            "pg_advisory_unlock",
            "pg_advisory_unlock_shared",
            "pg_advisory_unlock_all",
            # The SQL text other queries ran, with its literals.
            "pg_stat_get_activity",
            "pg_stat_get_backend_activity",
            "pg_stat_statements",
            "pg_prepared_statement",
            "pg_cursor",
            # Write-ahead log, backup and replication. Reading a slot returns changed rows.
            "pg_logical_emit_message",
            "pg_logical_slot_get_changes",
            "pg_logical_slot_get_binary_changes",
            "pg_logical_slot_peek_changes",
            "pg_logical_slot_peek_binary_changes",
            "pg_create_logical_replication_slot",
            "pg_create_physical_replication_slot",
            "pg_copy_logical_replication_slot",
            "pg_copy_physical_replication_slot",
            "pg_drop_replication_slot",
            "pg_replication_slot_advance",
            "pg_sync_replication_slots",
            "pg_replication_origin_advance",
            "pg_replication_origin_create",
            "pg_replication_origin_drop",
            "pg_replication_origin_session_reset",
            "pg_replication_origin_session_setup",
            "pg_replication_origin_xact_reset",
            "pg_replication_origin_xact_setup",
            "pg_get_wal_block_info",
            "pg_backup_start",
            "pg_backup_stop",
            "pg_start_backup",
            "pg_stop_backup",
            "pg_create_restore_point",
            "pg_switch_wal",
            "pg_promote",
            "pg_wal_replay_pause",
            "pg_wal_replay_resume",
            # dblink: another server, SQL in a string, or a row read by its primary key.
            "dblink_connect",
            "dblink_connect_u",
            "dblink_disconnect",
            "dblink_open",
            "dblink_fetch",
            "dblink_close",
            "dblink_send_query",
            "dblink_get_result",
            "dblink_cancel_query",
            "dblink_is_busy",
            "dblink_get_connections",
            "dblink_get_notify",
            "dblink_error_message",
            "dblink_current_query",
            "dblink_get_pkey",
            "dblink_build_sql_insert",
            "dblink_build_sql_update",
            "dblink_build_sql_delete",
            # These run SQL passed as a string, or read a table, a schema or the whole database
            # by name, which would bypass the table allowlist.
            "query_to_xml",
            "query_to_xmlschema",
            "query_to_xml_and_xmlschema",
            "cursor_to_xml",
            "cursor_to_xmlschema",
            "table_to_xml",
            "table_to_xmlschema",
            "table_to_xml_and_xmlschema",
            "schema_to_xml",
            "schema_to_xmlschema",
            "schema_to_xml_and_xmlschema",
            "database_to_xml",
            "database_to_xmlschema",
            "database_to_xml_and_xmlschema",
            "ts_stat",
            "ts_rewrite",
            "crosstab",
            "crosstab2",
            "crosstab3",
            "crosstab4",
            "connectby",
            "xpath_table",
            "get_raw_page",
        }
    ),
    "mysql": frozenset(
        {
            # Named locks, shared by the whole server
            "get_lock",
            "release_lock",
            "release_all_locks",
            "is_free_lock",
            "is_used_lock",
            # Wait for replication, up to forever
            "master_pos_wait",
            "source_pos_wait",
            "wait_for_executed_gtid_set",
            "wait_until_sql_thread_after_gtids",
            # Change replication or the redo log
            "asynchronous_connection_failover_add_managed",
            "asynchronous_connection_failover_add_source",
            "asynchronous_connection_failover_delete_managed",
            "asynchronous_connection_failover_delete_source",
            "asynchronous_connection_failover_reset",
            "group_replication_disable_member_action",
            "group_replication_enable_member_action",
            "group_replication_reset_member_actions",
            "group_replication_set_as_primary",
            "group_replication_set_communication_protocol",
            "group_replication_set_write_concurrency",
            "group_replication_switch_to_multi_primary_mode",
            "group_replication_switch_to_single_primary_mode",
            "innodb_redo_log_archive_flush",
            "innodb_redo_log_archive_start",
            "innodb_redo_log_archive_stop",
            "innodb_redo_log_consumer_advance",
            "innodb_redo_log_consumer_register",
            "innodb_redo_log_consumer_unregister",
            "innodb_redo_log_sharp_checkpoint",
            "innodb_set_open_files_limit",
            # What other sessions are running
            "ps_thread_stack",
            "ps_thread_trx_info",
            # Encryption keys
            "keyring_key_fetch",
            "keyring_key_generate",
            "keyring_key_remove",
            "keyring_key_store",
            # Run a command on the server (lib_mysqludf_sys)
            "sys_exec",
            "sys_eval",
        }
    ),
    "tsql": frozenset(
        {
            "xp_dirtree",
            "xp_fileexist",
            "xp_regread",
            "xp_subdirs",
            "sp_executesql",
            "openxml",
            # The source of views and procedures, and names of closed objects by number
            "object_definition",
            "object_name",
            "col_name",
            "index_col",
        }
    ),
    "oracle": frozenset(
        {
            # The supplied packages run SQL from a string, read files, reach the network, wait or
            # change the server. All of them are denied except ORACLE_HARMLESS.
            *ORACLE_FAMILIES,
            "owa_util.*",
            "ctxsys.*",
            "ctx_*",
            "sdo_tune.*",
            "apex_exec.*",
            "apex_util.*",
            "apex_web_service.*",
            # A table or a URL as a path in a string: DBURITYPE('/HR/EMPLOYEES').getXML()
            "dburitype",
            "xdburitype",
            "httpuritype",
            "urifactory.*",
            "sys_dburigen",
            # XQuery and XSLT read tables through fn:collection("oradb:/...") and document()
            "xmlquery",
            "xmlexists",
            "xmltransform",
            "transform",
            # A handle to a server file
            "bfilename",
            "nextval",
        }
    ),
    "sqlite": frozenset({"edit", "fts3_tokenizer"}),
    "duckdb": frozenset(
        {
            "read_csv",
            "read_csv_auto",
            "read_parquet",
            "parquet_scan",
            "read_json",
            "read_json_auto",
            "read_ndjson",
            "read_text",
            "read_blob",
            "glob",
            "sniff_csv",
            "query",
            "query_table",
            "getenv",
            "sqlite_scan",
            "postgres_scan",
            "mysql_scan",
            "iceberg_scan",
            "delta_scan",
            # Runs the query inside a JSON document
            "json_execute_serialized_sql",
            # Sequences, settings (they can hold credentials), the source of views, and the log
            "nextval",
            "setval",
            "current_setting",
            "pg_get_viewdef",
            "write_log",
            "enable_logging",
            "disable_logging",
            "truncate_duckdb_logs",
            "enable_profiling",
            "disable_profiling",
        }
    ),
    # https://docs.snowflake.com/en/sql-reference/functions-all
    "snowflake": frozenset(
        {
            "system$wait",
            "system$abort_session",
            "system$cancel_all_queries",
            "system$cancel_query",
            "system$send_email",
            "system$set_return_value",
            "system$log",
            # Stage and file level reads, and the URL the caller could then fetch itself.
            "get_presigned_url",
            "get_stage_location",
            "build_stage_file_url",
            "get_absolute_path",
            "get_ddl",
            "nextval",
        }
    ),
    # https://cloud.google.com/bigquery/docs/reference/standard-sql/functions-all
    "bigquery": frozenset(
        {
            # Runs the SQL string on a Cloud SQL instance.
            "external_query",
            "load_data",
        }
    ),
    # https://clickhouse.com/docs/sql-reference/table-functions
    "clickhouse": frozenset(
        {
            "url",
            "urlcluster",
            "file",
            "filecluster",
            "s3",
            "s3cluster",
            "hdfs",
            "hdfscluster",
            "remote",
            "remotesecure",
            "jdbc",
            "odbc",
            "mysql",
            "postgresql",
            "sqlite",
            "mongodb",
            "redis",
            "executable",
            "input",
            "azureblobstorage",
            "gcs",
            "iceberg",
            "deltalake",
            "sleepeachrow",
            # Read a dictionary or a Join table named in a string
            "dict*",
            "joinget",
            "joingetornull",
            # `IN` as a function: the second argument may be a table
            "in",
            "notin",
            "globalin",
            "globalnotin",
            "nullin",
            "notnullin",
            "globalnullin",
            "globalnotnullin",
            "inignoreset",
            "notinignoreset",
            "globalinignoreset",
            "globalnotinignoreset",
            "nullinignoreset",
            "notnullinignoreset",
            "globalnullinignoreset",
            "globalnotnullinignoreset",
            # Names, settings and keys of the server, and models read from its disk
            "hascolumnintable",
            "currentdatabases",
            "getsetting",
            "getsettingordefault",
            "getserversetting",
            "getmergetreesetting",
            "getmacro",
            "getclienthttpheader",
            "showcertificate",
            "catboostevaluate",
            "evalmlmethod",
            "naivebayesclassifier",
            "addresstoline",
            "addresstolinewithinlines",
            "addresstosymbol",
            # Writes a counter in Keeper
            "generateserialid",
        }
    ),
    # https://trino.io/docs/current/connector/system.html. Trino's file and network access lives
    # in table functions and connector tables, which the table allowlist already refuses; what is
    # left here is the query-history surface.
    "trino": frozenset(
        {
            "system.query",
            "system.slow_query",
            "system.runtime.queries",
            # Send the text to a language model
            "ai_*",
        }
    ),
}


# MariaDB has the functions of MySQL, and these of its own.
BY_DIALECT["mariadb"] = BY_DIALECT["mysql"] | {
    # Sequences: the first two change them, the last one reads one that is not in the policy
    "nextval",
    "setval",
    "lastval",
    # Wait for replication or for the cluster, up to forever
    "master_gtid_wait",
    "wsrep_sync_wait_upto_gtid",
    # A position in the binary log, and the state of the cluster
    "binlog_gtid_pos",
    "wsrep_last_seen_gtid",
    "wsrep_last_written_gtid",
    # As many rounds of hashing as the query asks for
    "kdf",
    # Run SQL on another server (Spider), or a command in Mroonga
    "spider_direct_sql",
    "spider_bg_direct_sql",
    "spider_copy_tables",
    "spider_flush_table_mon_list",
    "spider_ping_table",
    "mroonga_command",
}


def default_denylist(dialect: str) -> frozenset[str]:
    """The built-in denylist for a dialect."""
    return COMMON | BY_DIALECT.get(dialect, frozenset())
