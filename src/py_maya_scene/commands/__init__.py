"""`maya.cmds` commands on a scene file, `Scene.cmds`."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from ..resolvers.type_details import creation
from . import attributes, connections, edits, node_edits, nodes, references, scenes
from .flags import long_flags
from .names import Names

if TYPE_CHECKING:
    from ..models.scene import Scene


class Commands:
    """`maya.cmds` on a scene file, as in `scene.cmds.ls(type="mesh")`.

    Commands take the arguments and flags of `maya.cmds`, flags by long or
    short name, and answer what Maya answers once it has opened the file
    without loading its references. Edits change the scene as the same
    command does in Maya, `Scene.save_as` writes them. Names come back as
    Maya gives them, the shortest that names one node. A flag Maya has and
    py_maya_scene does not handle yet raises `NotImplementedError`.
    """

    def __init__(self, scene: Scene) -> None:
        self._scene = scene
        self._names: Names | None = None
        self._wiring: connections.Wiring | None = None
        # The count of the scene's wholesale renames the wiring was read at
        self._resets = -1
        # Compounds `addAttr` holds until their children are added
        self._compounds: dict[tuple[int, str], edits.Compound] = {}

    def _node_names(self) -> Names:
        if self._names is None:
            self._names = Names(self._scene)
        return self._names

    def _connections(self) -> connections.Wiring:
        """The connections, which edit commands keep in step, read again
        after `Scene.replace_strings`."""
        if self._wiring is None or self._resets != self._scene._resets:
            self._wiring = connections.Wiring(self._node_names())
            self._resets = self._scene._resets
        return self._wiring

    def ls(self, *args: Any, **flags: Any) -> list[str]:
        """The nodes of the scene, or those the names, patterns and flags
        pick. `materials` and `textures` are the nodes of Maya's default
        shader and texture lists."""
        flags = long_flags("ls", flags)
        wiring = None
        if flags.get("materials") or flags.get("textures"):
            wiring = self._connections()
        return nodes.ls(self._node_names(), args, flags, wiring)

    def objExists(self, *args: Any) -> bool:  # noqa: N802
        """Whether a node goes by that name. A name several nodes share exists."""
        return nodes.obj_exists(self._node_names(), args)

    def nodeType(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The type of a node, with `inherited` the types it inherits too."""
        return nodes.node_type(self._node_names(), args, long_flags("nodeType", flags))

    def setAttr(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Set the value of a plug, given in the scene's units, and with
        `lock`, `keyable` and `channelBox` its flags. Maya's `RuntimeError`
        for a plug that is locked or connected and for a number past its
        limits, unless `clamp` is asked. Text needs `type="string"`."""
        edits.set_attr(self._connections(), args, long_flags("setAttr", flags))

    def connectAttr(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Connect a plug to another and return what Maya prints. Maya's
        `RuntimeError` for a destination that is locked or connected, unless
        `force` is asked, and for kinds of value that do not go together.
        `nextAvailable` takes the next free element of a multi. A connection
        Maya would put a `unitConversion` node on raises `NotImplementedError`."""
        flags = long_flags("connectAttr", flags)
        return edits.connect_attr(self._scene, self._connections(), args, flags)

    def disconnectAttr(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Remove the connection from a plug to another and return what Maya
        prints. The destination keeps the value its source gave, and raises
        `NotImplementedError` when that value is one Maya computes."""
        flags = long_flags("disconnectAttr", flags)
        return edits.disconnect_attr(self._scene, self._connections(), args, flags)

    def addAttr(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Add an attribute to nodes, with the flags of Maya's command. A
        compound is made once its children are all added, as in Maya.
        Numbers given for a default or a limit are in centimetres, radians
        and seconds, as Maya takes them."""
        flags = long_flags("addAttr", flags)
        names = self._node_names()
        edits.add_attr(self._scene, names, self._compounds, args, flags)

    def deleteAttr(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Remove an attribute the file added to a node, with its children,
        its values and its connections."""
        flags = long_flags("deleteAttr", flags)
        edits.delete_attr(self._scene, self._connections(), args, flags)

    def createNode(self, *args: Any, **flags: Any) -> str | None:  # noqa: N802
        """Add a node of a type, named and parented as `createNode` does. A
        shape made with no parent gets a transform of its own. The node
        starts with the values Maya gives a new node of its type."""
        names = self._node_names()
        flags = long_flags("createNode", flags)
        node = node_edits.create_node(self._scene, names, args, flags)
        if node is None:
            return None
        made = creation(node.type, self._scene.version)
        assert made is not None  # a type `create_node` knows
        for source, attribute in made.connections:
            plugs = (source, f"{node.path}.{attribute}")
            edits.connect_attr(self._scene, self._connections(), plugs, {})
        return names.name(node)

    def delete(self, *args: Any, **flags: Any) -> None:
        """Remove nodes, with what is under them, their connections and the
        nodes Maya deletes along, such as the animation curves of a deleted
        node. The plugs they drove keep the values they gave."""
        flags = long_flags("delete", flags)
        # The connections left keep the elements they had, as in Maya
        node_edits.delete(self._scene, self._connections(), args, flags)

    def parent(self, *args: Any, **flags: Any) -> list[str] | None:
        """Move nodes under the last one named, or under the world with
        `world`, and return their new names. Without `relative` Maya keeps
        the place of a node by changing its values, which is handled where
        no parent moves it."""
        names = self._node_names()
        flags = long_flags("parent", flags)
        moved = node_edits.parent(self._scene, names, args, flags)
        if moved is None:
            return None
        return [names.name(node) for node in moved]

    def rename(self, *args: Any, **flags: Any) -> str:
        """Rename a node and return its new name. As in Maya, a name a
        sibling has gets the next free number, characters names cannot have
        become `_`, and the shapes of a transform follow unless
        `ignoreShape` is asked."""
        flags = long_flags("rename", flags)
        names = self._node_names()
        node = edits.rename(self._scene, names, args, flags)
        return names.name(node, node.path if node.is_dag else node.name)

    def lockNode(self, *args: Any, **flags: Any) -> list[bool] | None:  # noqa: N802
        """Lock nodes, or unlock them with `lock=False`. With `query`,
        whether they are locked."""
        flags = long_flags("lockNode", flags)
        names = self._node_names()
        if flags.pop("query", False):
            return nodes.lock_node(names, args, flags)
        edits.lock_node(names, args, flags)
        return None

    def listRelatives(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The children of DAG nodes, or their parents, shapes or descendants.
        `None` when there is none, as in Maya."""
        flags = long_flags("listRelatives", flags)
        names = self._node_names()
        return nodes.list_relatives(names, args, flags, self._connections)

    def listConnections(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The nodes connected to nodes or plugs, or with `plugs` the plugs.
        A shape goes by its transform unless `shapes` is set. `None` when
        nothing is connected, as in Maya."""
        flags = long_flags("listConnections", flags)
        return connections.list_connections(self._connections(), args, flags)

    def connectionInfo(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Whether a plug is a source or a destination, and the plugs at the
        other end of its connections."""
        flags = long_flags("connectionInfo", flags)
        return connections.connection_info(self._connections(), args, flags)

    def isConnected(self, *args: Any, **flags: Any) -> bool:  # noqa: N802
        """Whether the first plug is connected to the second."""
        flags = long_flags("isConnected", flags)
        return connections.is_connected(self._connections(), args, flags)

    def getAttr(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The value of a plug in the scene's units, or with `lock`,
        `keyable`, `channelBox`, `settable`, `type` or `asString` what the
        flag asks of it. A connected plug gives the value of the plug that
        drives it, unless Maya computes that one. As in Maya, data that is
        neither numbers nor text, as a mesh or an `Int64Array`, gives `None`."""
        flags = long_flags("getAttr", flags)
        return attributes.get_attr(self._connections(), args, flags)

    def listAttr(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The attributes of nodes by long name, or those `userDefined`,
        `keyable`, `locked` or `channelBox` pick. `None` when there is none."""
        flags = long_flags("listAttr", flags)
        return attributes.list_attr(self._node_names(), args, flags)

    def attributeQuery(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """What the node type or the file's `addAttr` says of an attribute
        of `node`, its names, type, parent, children, default and limits."""
        flags = long_flags("attributeQuery", flags)
        return attributes.attribute_query(self._node_names(), args, flags)

    def referenceQuery(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """What the file holds of a reference, named by its reference node
        or its file, as Maya gives it while the reference is not loaded. Its
        file, its reference node and the edits made on it."""
        flags = long_flags("referenceQuery", flags)
        return references.reference_query(self._node_names(), args, flags)

    def sets(self, *args: Any, **flags: Any) -> list[str] | None:
        """With `query`, the members of a set. `None` when it has none."""
        flags = long_flags("sets", flags)
        return connections.sets(self._connections(), args, flags)

    def file(self, *args: Any, **flags: Any) -> Any:
        """With `query`, the path of the scene (`sceneName`), its file type
        (`type`) or the files it references (`reference`), and for a
        referenced file its `namespace` or its `referenceNode`."""
        return scenes.file(self._scene, args, long_flags("file", flags))

    def fileInfo(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Store a value for a key, or with `remove` drop a key. With
        `query`, the keys and values in turn, or the value of one key."""
        flags = long_flags("fileInfo", flags)
        if flags.pop("query", False):
            return scenes.file_info(self._scene, args, flags)
        edits.file_info(self._scene, args, flags)
        return None

    def currentUnit(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """With `query`, the linear, angle or time unit of the scene."""
        flags = long_flags("currentUnit", flags)
        return scenes.current_unit(self._scene, args, flags)

    def namespaceInfo(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Every namespace of the scene, with `listOnlyNamespaces` and `recurse`."""
        flags = long_flags("namespaceInfo", flags)
        return scenes.namespace_info(self._node_names(), args, flags)
