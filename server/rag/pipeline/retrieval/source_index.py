"""Small, per-bundle postings for source paths and the folder hierarchy."""
from array import array
from collections import defaultdict
from heapq import merge

from pipeline.folder_selection.registry import canonicalize_folder_path


class SourceIndex:
    """Index row numbers only. Authorization and scope are checked by BM25."""

    def __init__(self, chunks):
        self.files = defaultdict(lambda: array("I"))
        self.clusters = defaultdict(lambda: array("I"))
        self.folders = defaultdict(lambda: array("I"))
        parents = {}
        for index, row in enumerate(chunks):
            cluster = row.get("cluster")
            if self.clusters is not None and isinstance(cluster, str):
                self.clusters[cluster].append(index)
            elif isinstance(cluster, list):
                # A list-valued field can match more than one target.
                self.clusters = None
            path = row.get("relative_path")
            if not path or not isinstance(path, str):
                continue
            self.files[path].append(index)
            if path not in parents:
                folder = canonicalize_folder_path(path, strip_filename=True)
                parts = folder.split("/") if folder else []
                parents[path] = ["/".join(parts[:n]) for n in range(1, len(parts) + 1)]
            for folder in parents[path]:
                self.folders[folder].append(index)

    @staticmethod
    def _union(postings, values):
        rows = [postings[key] for key in set(values) if key in postings]
        if len(rows) == 1:
            return rows[0]
        return merge(*rows)

    def candidates(self, filters, folders=()):
        """Return an ordered superset or None when a full scan is needed."""
        if folders:
            paths = {canonicalize_folder_path(f) for f in folders} - {None}
            # Remove descendants already covered by a selected ancestor.
            roots = [p for p in paths if not any(p.startswith(other + "/") for other in paths)]
            return self._union(self.folders, roots)
        if not filters:
            return None
        if "$and" in filters:
            for part in filters["$and"]:
                rows = self.candidates(part)
                if rows is not None:
                    return rows
            return None
        if "$or" in filters or "$not" in filters:
            return None
        for key, postings in (("relative_path", self.files), ("cluster", self.clusters)):
            if postings is None:
                continue
            condition = filters.get(key)
            if isinstance(condition, dict):
                if set(condition) == {"$in"}:
                    values = condition["$in"]
                    if isinstance(values, (list, tuple)) and all(isinstance(c, str) and c for c in values):
                        return self._union(postings, values)
                if set(condition) != {"$eq"}:
                    continue
                condition = condition["$eq"]
            if isinstance(condition, str) and condition:
                return postings.get(condition, ())
        return None
