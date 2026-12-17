"""Small process-local caches for expensive, self-contained conversions."""

import atexit
from collections import OrderedDict
from threading import Lock


class ModelCache[K, V]:
    """Keep the most recent conversions private to the converter.

    Only large inputs benefit from avoiding analysis. Skip exceptionally
    large inputs as well so the cache cannot retain arbitrary source files.
    The key includes input content, never just a file name or modification time.
    """

    def __init__(self) -> None:
        """Create an empty cache."""
        self._entries: OrderedDict[K, V] = OrderedDict()
        self._lock = Lock()
        # SWIG needs its type registry to destroy the native snapshots.
        # Release them before Python tears down the extension modules.
        atexit.register(self._entries.clear)

    @staticmethod
    def eligible(text: str) -> bool:
        """Only cache standalone XML documents in the supported size range."""
        return 64 * 1024 <= len(text) <= 4 * 1024**2 and "<!DOCTYPE" not in text

    def get(self, key: K) -> V | None:
        """Look up a private snapshot, promoting a hit."""
        with self._lock:
            result = self._entries.get(key)
            if result is not None:
                self._entries.move_to_end(key)
            return result

    def put(self, key: K, value: V) -> None:
        """Store a snapshot and evict the least recently used entry."""
        with self._lock:
            self._entries[key] = value
            self._entries.move_to_end(key)
            if len(self._entries) > 4:
                self._entries.popitem(last=False)
