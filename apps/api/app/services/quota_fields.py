"""Administrative quotas for import paths and browser grants, not parser/security budgets."""
# API name on the account -> instance column, lowest legal instance setting, maximum, fresh default.
# -1 preserves the legacy per-file policy for streams. 0 means no additional product quota.
EXTRA = {
    "import_files": ("maximum_import_files", 0, 1000, 500),
    "append_size_mb": ("maximum_append_size_mb", -1, 2147483647, -1),
    "plugin_size_mb": ("maximum_plugin_size_mb", -1, 2147483647, -1),
    "import_total_mb": ("maximum_import_total_mb", 0, 10240, 0),
    "attachment_size_mb": ("maximum_attachment_size_mb", 0, 10240, 0),
    "attachment_batch_count": ("maximum_attachment_batch_count", 0, 2147483647, 500),
    "attachment_batch_mb": ("maximum_attachment_batch_mb", 0, 2147483647, 2048),
    "export_batch_count": ("maximum_export_batch_count", 0, 2147483647, 5000),
    "export_selected_count": ("maximum_export_selected_count", 0, 2147483647, 100000),
    "extension_devices": ("maximum_extension_devices", 0, 2147483647, 32),
    "extension_grant_days": ("extension_grant_days", 1, 3650, 30),
}
