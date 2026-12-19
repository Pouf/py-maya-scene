"""The names Maya's commands take and give for the nodes of a scene."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Tuple

from ..dag_paths import last_name, names_path, path_parts

if TYPE_CHECKING:
    from ..models.node import Node
    from ..models.scene import Scene

# A node and one of its paths, its name for a node outside the DAG
Named = Tuple["Node", str]
# A name Maya reads, names apart, with namespaces, paths and wildcards
_NAME = re.compile(r"(?:(?:\||->\|?|:)?[A-Za-z_*?][A-Za-z0-9_*?]*)+")


def parses(name: str) -> bool:
    """Whether Maya reads `name` as the name of a node."""
    return _NAME.fullmatch(name) is not None


class Names:
    """Every node Maya has for a scene, by the names its commands use. It
    reads the scene's own index of names, which edits keep in step."""

    def __init__(self, scene: Scene) -> None:
        self.scene = scene
        # Maya's order, default nodes first, in place as nodes come and go
        self.nodes = scene._all_nodes()
        self.order = scene._order
        self._partial: dict[str, dict[str, str]] = {}
        self._naming = scene._naming

    def _named(self, last: str) -> list[Named]:
        """The nodes whose name is `last`, each with each of its paths."""
        found = []
        for node in self.scene._names().get(last, ()):
            for path in node.paths if node.is_dag else [node.name]:
                found.append((node, path))
        unstored = self.scene._unstored.get(last)
        if unstored is not None:
            found.append((unstored, last))
        return found

    def name(self, node: Node, path: str | None = None) -> str:
        """The name Maya gives the node, the shortest end of its path that no
        other node shares."""
        if not node.is_dag:
            return node.name
        return self._short_name(node.path if path is None else path)

    def _short_name(self, path: str) -> str:
        if "->" in path:
            # A node under a shape goes by the shape, then by its own name
            # when no other node has it, else by its whole path under the shape
            shape, _, below = path.rpartition("->|")
            own = last_name(below)
            if len(self._named(own)) > 1:
                own = f"|{below}"
            return f"{self._short_name(shape)}->{own}"
        return self._partial_names(last_name(path))[path]

    def _partial_names(self, last: str) -> dict[str, str]:
        """The shortest unique end of each path whose last name is `last`."""
        if self._naming != self.scene._naming:
            # Names changed since they were read
            self._partial.clear()
            self._naming = self.scene._naming
        names = self._partial.get(last)
        if names is not None:
            return names
        names = {}
        parts = {}
        for _, path in self._named(last):
            parts[path] = [part for part in path_parts(path)[::2] if part]
        pending = list(parts)
        count = 1
        while pending:
            ends: dict[tuple[str, ...], int] = {}
            for path_names in parts.values():
                end = tuple(path_names[-count:])
                ends[end] = ends.get(end, 0) + 1
            unnamed = []
            for path in pending:
                end = tuple(parts[path][-count:])
                # Maya finds the first name of a partial path on its own, so
                # one that several nodes have does not start a name
                if ends[end] == 1 and (count == 1 or len(self._named(end[0])) == 1):
                    names[path] = "|".join(end)
                elif count >= len(parts[path]):
                    # Every end of the path ends another one too
                    names[path] = path
                else:
                    unnamed.append(path)
            pending = unnamed
            count += 1
        self._partial[last] = names
        return names

    def find(self, name: str) -> list[Named]:
        """The nodes `name` names, each with the path it matched. A name
        several nodes share gives them all, the newest first as Maya does."""
        if name.startswith(":"):
            # The root namespace
            name = name[1:]
        if "*" in name or "?" in name:
            return self._matching(name)
        found = []
        for node, path in self._named(last_name(name)):
            if names_path(name, path):
                found.append((node, path))
        return self.sorted(found)

    def _matching(self, pattern: str) -> list[Named]:
        """The nodes a pattern with `*` or `?` matches. A wildcard stays
        within one name, it crosses neither `|` nor a namespace."""
        text = re.escape(pattern).replace(r"\*", "[^:|]*").replace(r"\?", "[^:|]")
        last = re.compile(text.rsplit(r"\|", 1)[-1])
        whole = re.compile(text if pattern.startswith("|") else f"(?:.*[|])?{text}")
        found = []
        for name in [*self.scene._names(), *self.scene._unstored]:
            if last.fullmatch(name) is None:
                continue
            for node, path in self._named(name):
                if whole.fullmatch(path) is not None:
                    found.append((node, path))
        return self.sorted(found, pattern.count("|") + 1 - pattern.startswith("|"))

    def sorted(self, found: list[Named], levels: int = 1) -> list[Named]:
        """One entry per node, by name then newest first, the order Maya
        gives the nodes a name or a type picks. A pattern of several levels
        sorts by the names of as many levels."""
        seen = set()
        unique = []
        for node, path in found:
            if id(node) not in seen:
                seen.add(id(node))
                unique.append((node, path))

        def key(named: Named) -> tuple[list[str], int]:
            names = [part for part in path_parts(named[1])[::2] if part]
            return names[-levels:], -self.order[id(named[0])]

        unique.sort(key=key)
        return unique

    def pick(self, name: str) -> list[Named]:
        """The nodes `name` names, several only for a pattern with `*` or `?`."""
        if not parses(name):
            raise TypeError(f"Object {name} is invalid")
        found = self.find(name)
        if not found:
            raise ValueError(f"No object matches name: {name}")
        if len(found) > 1 and "*" not in name and "?" not in name:
            raise ValueError(f"More than one object matches name: {name}")
        return found

    def one(self, name: str) -> Named:
        """The one node `name` names."""
        found = self.pick(name)
        if len(found) > 1:
            raise ValueError(f"More than one object matches name: {name}")
        return found[0]
