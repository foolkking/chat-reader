"""Tiny byte budgets for existing serializer failure-path tests.

Production policy uses whole MiB, now overrides environment settings. Inject at
the serializer's existing settings boundary to retain the original 8/10/50-byte
failure scenarios, without changing production quota semantics or assertions.
The API policy/ownership tests exercise actual stored administrator values.
"""
def bind_export_budget(monkeypatch):
    from app.core.config import get_settings
    from app.services.exporting import attachment_bundle, conversation_batch, plain_export, context_package
    for module in (attachment_bundle, conversation_batch, plain_export, context_package):
        monkeypatch.setattr(module, 'get_settings', get_settings)
