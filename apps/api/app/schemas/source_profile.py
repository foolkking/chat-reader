"""Source identity shared by the streaming parsers and HTTP previews."""
from enum import StrEnum


class SourceProfile(StrEnum):
    chatgpt_exporter_json = "chatgpt_exporter_json"
    chatgpt_exporter_markdown = "chatgpt_exporter_markdown"
    chatgpt_exporter_combo = "chatgpt_exporter_combo"
    chat_reader_canjson_v1 = "chat_reader_canjson_v1"
    chat_reader_canjson_v2 = "chat_reader_canjson_v2"
    unknown = "unknown"
