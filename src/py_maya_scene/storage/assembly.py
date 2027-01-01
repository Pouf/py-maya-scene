"""The storage of a scene with the files its loaded references bring."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Collection, Sequence

from .base import SceneStorage

if TYPE_CHECKING:
    from ..binary.scene_chunks import ReferenceChunk
    from ..units import Units
    from .base import (
        ConnectionRecord,
        InstanceRecord,
        NodeRecord,
        Plugin,
        ReferenceRecord,
        RelationshipRecord,
        Replacer,
    )


class Assembly(SceneStorage):
    """The storage of a file, `main`, with those of the files its references
    load, `parts`. What is added goes to `main`, and the records of a part
    are read and removed there. What makes a record of a part another one
    stays out, the scene keeps that as reference edits."""

    def __init__(self, main: SceneStorage) -> None:
        self.main = main
        # The connections of the parts, with the part of each
        self._linked: dict[int, SceneStorage] = {}
        self.codepage = main.codepage
        self.internal_units = main.internal_units
        self.extension = main.extension

    def own(self) -> SceneStorage:
        return self.main

    def _all(self) -> list[SceneStorage]:
        return [self.main, *self.parts]

    def add_parts(self, parts: list[SceneStorage]) -> None:
        self.parts = [*self.parts, *parts]
        for part in parts:
            for record in part.connections():
                self._linked[id(record)] = part

    def remove_parts(self, parts: list[SceneStorage]) -> None:
        gone = {id(part) for part in parts}
        self.parts = [part for part in self.parts if id(part) not in gone]
        for part in parts:
            for record in part.connections():
                del self._linked[id(record)]

    def part_of(self, record: ConnectionRecord) -> SceneStorage | None:
        return self._linked.get(id(record))

    def swap_strings(self, replacer: Replacer) -> None:
        raise NotImplementedError("replacing strings with loaded references")

    def to_bytes(self) -> bytes:
        raise NotImplementedError("the bytes of a scene with loaded references")

    @property
    def version(self) -> str:
        return self.main.version

    @property
    def units(self) -> Units:
        return self.main.units

    @property
    def file_info(self) -> dict[str, str]:
        return self.main.file_info

    def set_file_info(self, key: str, value: str) -> None:
        self.main.set_file_info(key, value)

    def remove_file_info(self, key: str) -> None:
        self.main.remove_file_info(key)

    @property
    def plugins(self) -> list[Plugin]:
        found = {}
        for storage in self._all():
            for plugin in storage.plugins:
                found.setdefault(plugin.name, plugin)
        return list(found.values())

    def nodes(self) -> list[NodeRecord]:
        return [record for storage in self._all() for record in storage.nodes()]

    def add_node(
        self,
        node_type: str,
        name: str,
        parent: str | None,
        uuid: str,
        transform: bool,
        shared: bool,
    ) -> NodeRecord:
        return self.main.add_node(node_type, name, parent, uuid, transform, shared)

    def adopt_plugins(self, source: SceneStorage) -> None:
        self.main.adopt_plugins(source)

    def add_default(self, name: str) -> NodeRecord:
        return self.main.add_default(name)

    def remove_nodes(self, records: Collection[NodeRecord]) -> None:
        self.main.remove_nodes(records)

    def move_last(self, records: Sequence[NodeRecord]) -> None:
        # A referenced node stays where its file has it
        own = {id(record) for record in self.main.nodes()}
        self.main.move_last([record for record in records if id(record) in own])

    def references(self) -> list[ReferenceRecord]:
        return self.main.references()

    def add_reference(
        self, value: ReferenceChunk, after: ReferenceRecord | None
    ) -> ReferenceRecord:
        return self.main.add_reference(value, after)

    def remove_references(self, records: Collection[ReferenceRecord]) -> None:
        self.main.remove_references(records)

    def connections(self) -> list[ConnectionRecord]:
        # A referenced file is there before what the file connects to it
        found = []
        for storage in [*self.parts, self.main]:
            found += storage.connections()
        return found

    def add_connection(
        self, source: str, destination: str, next_available: bool
    ) -> ConnectionRecord:
        return self.main.add_connection(source, destination, next_available)

    def join_part(
        self, part: SceneStorage, source: str, destination: str
    ) -> ConnectionRecord:
        """Add a connection to one of the parts."""
        record = part.add_connection(source, destination, False)
        self._linked[id(record)] = part
        return record

    def remove_connections(self, records: Collection[ConnectionRecord]) -> None:
        gone: dict[int, tuple[SceneStorage, list[ConnectionRecord]]] = {}
        for record in records:
            storage = self._linked.pop(id(record), self.main)
            gone.setdefault(id(storage), (storage, []))[1].append(record)
        for storage, removed in gone.values():
            storage.remove_connections(removed)

    def relationships(self) -> list[RelationshipRecord]:
        found = []
        for storage in self._all():
            found += storage.relationships()
        return found

    def links(self) -> list[ConnectionRecord | RelationshipRecord]:
        found = []
        for storage in [*self.parts, self.main]:
            found += storage.links()
        return found

    def add_relationship(
        self, kind: str, node: str, plugs: Sequence[str]
    ) -> RelationshipRecord:
        return self.main.add_relationship(kind, node, plugs)

    def remove_relationship(self, record: RelationshipRecord) -> None:
        self.main.remove_relationship(record)

    def instances(self) -> list[InstanceRecord]:
        return [record for storage in self._all() for record in storage.instances()]

    def instance_anchors(self) -> list[NodeRecord | None]:
        found = []
        for storage in self._all():
            found += storage.instance_anchors()
        return found

    def add_instance(self, child: str, parent: str, after: NodeRecord) -> None:
        self.main.add_instance(child, parent, after)

    def remove_instances(self, records: Collection[InstanceRecord]) -> None:
        self.main.remove_instances(records)

    def move_instances_last(self, records: Sequence[InstanceRecord]) -> None:
        self.main.move_instances_last(records)

    def mark(self) -> Any:
        return self.main.mark()

    def changes_since(self, mark: Any) -> Any:
        return self.main.changes_since(mark)

    def bytes_without(self, changes: Any) -> bytes | None:
        return self.main.bytes_without(changes)

    def metadata(self) -> str | None:
        return self.main.metadata()

    def set_metadata(self, text: str) -> None:
        self.main.set_metadata(text)

    def check_text(self, text: str, path: bool) -> None:
        self.main.check_text(text, path)
