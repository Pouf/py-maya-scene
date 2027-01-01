"""`maya.cmds` commands on a scene file, `Scene.cmds`."""

from __future__ import annotations

import logging
from functools import partial
from itertools import chain
from typing import TYPE_CHECKING, Any

from ..collector import no_collection
from ..resolvers.file_attributes import maya_year
from ..resolvers.schema import TYPE_IDS
from . import (
    arguments,
    attributes,
    blend_targets,
    boxes,
    cache_files,
    channels,
    component_sets,
    components,
    connections,
    constraint_edits,
    constraints,
    curve_edits,
    curve_filters,
    curves,
    deformer_edits,
    display,
    duplicate,
    edit_removal,
    edits,
    expressions,
    fields,
    file_paths,
    geometry_edits,
    handle_deformers,
    history,
    ik_edits,
    image_planes,
    key_copies,
    key_edits,
    layer_edits,
    mesh_edits,
    mesh_maps,
    mesh_queries,
    mesh_walks,
    node_edits,
    node_removal,
    nodes,
    nurbs_edits,
    placing,
    point_edits,
    polygon_edits,
    poses,
    reference_files,
    references,
    render_layers,
    rig,
    scenes,
    script_nodes,
    selection,
    session,
    set_edits,
    shape_edits,
    shots,
    skin_edits,
    sounds,
    spaces,
    transfers,
    uv_links,
    weight_files,
)
from .deformer_making import NOTHING
from .flag_values import flag_value, read_flags
from .flags import CONFLICTING, NOT_ENOUGH, check_flags, strings
from .names import Names

if TYPE_CHECKING:
    from typing import Callable

    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.reference_values import Driven
    from ..models.scene import Scene
    from .names import Named

log = logging.getLogger(__name__)


class Commands:
    """`maya.cmds` on a scene file, as in `scene.cmds.ls(type="mesh")`.

    Commands take the arguments and flags of `maya.cmds`, flags by long or
    short name, and answer what Maya answers once it has opened the file.
    Edits change the scene as the same command does in Maya, `Scene.save_as`
    writes them. Names come back as Maya gives them, the shortest that names
    one node. A flag Maya has and py_maya_scene does not handle yet raises
    `NotImplementedError`.
    """

    def __init__(self, scene: Scene) -> None:
        self._scene = scene
        self._preferences = session.Preferences()
        self._plugins = session.Plugins(scene)
        self._auto_keyframe = session.AutoKeyframe()
        self._new_tangents = key_edits.NewTangents()
        # What `copyKey` or `cutKey` copied
        self._clips: key_copies.Copied = []
        self._interface = session.Interface()
        self._evaluation = session.Evaluation()
        self._playback: dict[str, Any] = dict(scenes.PLAYBACK_SESSION)
        self._hilited = selection.Hilited()
        # The level `displaySmoothness` gave each mesh, kept for the session
        self._smoothness: dict[Node, int] = {}
        self._names: Names | None = None
        self._wiring: connections.Wiring | None = None
        # The count of the scene's wholesale renames the wiring was read at
        self._resets = -1
        # Compounds `addAttr` holds until their children are added
        self._compounds: dict[tuple[int, str], edits.Compound] = {}
        self._selection = selection.Selection(scene)
        self._picking = mesh_walks.Constraint()
        # The nodes whose names `lockNode -lockName` locked, which no file keeps
        self._name_locked: list[Node] = []

    def _node_names(self) -> Names:
        if self._names is None:
            self._names = Names(self._scene)
        return self._names

    def _connections(self) -> connections.Wiring:
        """The connections, which edit commands keep in step, read again
        after `Scene.replace_strings`."""
        if self._wiring is None or self._resets != self._scene._resets:
            with no_collection():
                self._wiring = connections.Wiring(self._node_names(), self._wiring)
            self._wiring.selected_keys = self._selection.keys
            self._resets = self._scene._resets
        return self._wiring

    def _driven(self, attribute: Attribute) -> Driven:
        return attributes.driven(self._connections(), attribute)

    def _flags(self, command: str, flags: dict[str, Any]) -> dict[str, Any]:
        """The flags of a command by long name, their values checked."""
        year = maya_year(self._scene.version)
        return read_flags(self._scene.units, year, command, flags)

    def _read(
        self, command: str, args: tuple[Any, ...], flags: dict[str, Any]
    ) -> tuple[tuple[Any, ...], dict[str, Any]]:
        """The objects and the flags of a command, the flags by long name.
        Raises what Maya raises before it runs one."""
        flags = self._flags(command, flags)
        names = self._node_names()
        if not args and command in arguments.ON_DAG:
            # The components of a shape count once for a single node
            once = command in arguments.OF_ONE
            picked = self._selection.texts(names, once, in_dag=True)
            args = arguments.of_dag(command, picked, flags)

        def selected() -> bool:
            keys = self._selection.keys
            return bool(self._selection.texts(names) or keys.curves())

        return arguments.objects(names, command, args, flags, selected), flags

    def _or_selected(self, args: tuple[Any, ...]) -> tuple[Any, ...]:
        """The arguments, or what is selected when there are none."""
        names = self._node_names()
        if args:
            return nodes.spread(names, args)
        return tuple(self._selection.texts(names))

    def _read_selected(
        self, command: str, args: tuple[Any, ...], flags: dict[str, Any]
    ) -> tuple[tuple[Any, ...], dict[str, Any]]:
        """What `_read` gives, the selection for no object."""
        args, flags = self._read(command, args, flags)
        return self._or_selected(args), flags

    def _or_selected_keys(self, args: tuple[Any, ...]) -> tuple[Any, ...]:
        """The arguments of a key command, or what is selected when there
        are none. The command reads the patterns itself, a curve that a
        pattern finds with the node it drives counts once."""
        names = self._node_names()
        args = args or tuple(self._selection.texts(names))
        return component_sets.without_sets(names, self._connections, args)

    def _keys_asked(
        self, command: str, args: tuple[Any, ...], flags: dict[str, Any]
    ) -> tuple[tuple[Any, ...], dict[str, Any]]:
        """The arguments and flags of a key command. With no argument the
        keys selected count, then what is selected."""
        if command:
            curves.check_ranges(command, flags)
        keys = self._selection.keys
        held = [] if args else keys.curves()
        if not held or flags.get("animation") == "objects":
            args = self._or_selected_keys(args)
            return component_sets.without_points(self._connections, args), flags
        for flag in ("time", "index", "float"):
            if flags.get(flag) is not None:
                asked = "keyframes selected"
                if flags.get("animation") == "keys":
                    asked = "'-animation keys'"
                raise RuntimeError(
                    f"{command}Cannot use -time, -index, or -float flags with {asked}"
                )
        names = self._node_names()
        return tuple(names.name(node) for node in held), dict(flags, selected=keys)

    def select(self, *args: Any, **flags: Any) -> None:
        """Select nodes, plugs or components, with `add`, `deselect`,
        `toggle`, `clear`, `hierarchy`, `noExpand` and `allDagObjects`. A
        set stands for its members unless `noExpand`."""
        args, flags = self._read("select", args, flags)
        names = self._node_names()
        selection.select(names, self._connections, self._selection, args, flags)

    def ls(self, *args: Any, **flags: Any) -> list[str]:
        """The nodes of the scene, or those the names, patterns and flags
        pick, or what is selected with `selection`. `materials` and
        `textures` are the nodes of Maya's default shader and texture lists."""
        flags = self._flags("ls", flags)
        if flags.pop("hilite", False):
            found = self._hilited.texts(self._node_names())
            if found and (args or flags):
                raise NotImplementedError("ls of what is hilited with more")
            return found
        # The selection keeps its order
        ordered = flags.pop("orderedSelection", False)
        if flags.pop("selection", False) or ordered:
            if args:
                raise NotImplementedError("ls of names and the selection")
            if not set(flags) - {"long"}:
                full = bool(flags.get("long"))
                return self._selection.texts(self._node_names(), listed=True, full=full)
            args = self._or_selected(())
            if not args:
                return []
        words = strings(args)
        if any("." in word for word in words):
            return components.list_parts(
                self._node_names(), self._connections, words, flags
            )
        wiring = None
        if flags.get("materials") or flags.get("textures") or flags.get("visible"):
            wiring = self._connections()
        return nodes.ls(self._node_names(), args, flags, wiring)

    def objExists(self, *args: Any) -> bool:  # noqa: N802
        """Whether a node, a plug or a component goes by that name. A name
        several nodes share exists."""
        return nodes.obj_exists(self._node_names(), args)

    def nodeType(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The type of a node, or of the node of a plug or a component, with
        `inherited` the types it inherits too. `None` with no node, as in
        Maya, which does not take the selection."""
        flags = self._flags("nodeType", flags)
        if not args:
            return None
        return nodes.node_type(self._node_names(), args, flags)

    def objectType(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The type of a node, or with `isType` and `isAType` whether it is
        of a type, or of a type or one it inherits."""
        flags = self._flags("objectType", flags)
        return nodes.object_type(self._node_names(), args, flags)

    def setAttr(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Set the value of a plug, given in the scene's units, and with
        `lock`, `keyable` and `channelBox` its flags. Maya's `RuntimeError`
        for a plug that is locked or connected and for a number past its
        limits, unless `clamp` is asked. Text needs `type="string"`."""
        point_edits.set_attr(self._connections(), args, self._flags("setAttr", flags))

    def connectAttr(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Connect a plug to another and return what Maya prints. Maya's
        `RuntimeError` for a destination that is locked or connected, unless
        `force` is asked, and for kinds of value that do not go together.
        `nextAvailable` takes the next free element of a multi. A connection
        Maya would put a conversion node on gets one, as in Maya."""
        flags = self._flags("connectAttr", flags)
        return edits.connect_attr(self._scene, self._connections(), args, flags)

    def disconnectAttr(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Remove the connection from a plug to another and return what Maya
        prints. The destination keeps the value its source gave, and raises
        `NotImplementedError` when that value is one Maya computes. A
        conversion node the connection went through is deleted."""
        flags = self._flags("disconnectAttr", flags)
        return node_removal.disconnect(self._scene, self._connections(), args, flags)

    def addAttr(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Add an attribute to nodes, with the flags of Maya's command. A
        compound is made once its children are all added, as in Maya.
        Numbers given for a default or a limit are in centimetres, radians
        and seconds, as Maya takes them. With `query` or `edit`, what the
        file's `addAttr` holds of a plug, or its limits, default, nice name
        and enum names changed."""
        args, flags = self._read("addAttr", args, flags)
        names = self._node_names()
        if flags.pop("query", False):
            return edits.query_attr(names, nodes.first_of(names, args), flags)
        if flags.pop("edit", False):
            args = nodes.first_of(names, args)
            edits.edit_attr(self._scene, names, args, flags)
            return None
        args = self._or_selected(args)
        if "proxy" in flags:
            edits.add_proxy(
                self._scene, names, self._connections(), self._compounds, args, flags
            )
            return None
        for flag, taken in (("longName", "attributeAliasList"), ("shortName", "aal")):
            if flags.get(flag) == taken:
                side = flag.replace("Name", "").capitalize()
                raise RuntimeError(f"{side} name '{taken}' is reserved.")
        edits.add_attr(self._scene, names, self._compounds, args, flags)
        return None

    def deleteAttr(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Remove an attribute the file added to a node, with its children,
        its values and its connections. With `query`, those the node has."""
        args, flags = self._read_selected("deleteAttr", args, flags)
        return edits.delete_attr(self._scene, self._connections(), args, flags)

    def createNode(self, *args: Any, **flags: Any) -> str | None:  # noqa: N802
        """Add a node of a type, named and parented as `createNode` does. A
        shape made with no parent gets a transform of its own. The node
        starts with the values Maya gives a new node of its type."""
        flags = self._flags("createNode", flags)
        names = self._node_names()
        node = node_edits.create_node(
            self._scene, names, self._connections, args, flags
        )
        if node is None:
            shared = node_edits.shared_node(names, flags, strings(args)[0])
            if shared is not None and not flags.get("skipSelect"):
                self._selection.take(shared)
            return None
        if not flags.get("skipSelect"):
            self._selection.take(node)
        return self._node_names().name(node)

    def shadingNode(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Add a node as `createNode` does, put in Maya's list of shaders,
        textures or utilities with `asShader`, `asTexture` or `asUtility`,
        or a light in the default light set with `asLight`, and select it."""
        flags = self._flags("shadingNode", flags)
        node, selected = set_edits.shading_node(self._connections(), args, flags)
        self._selection.take(selected)
        return self._node_names().name(node)

    def delete(self, *args: Any, **flags: Any) -> None:
        """Remove nodes, with what is under them, their connections and the
        nodes Maya deletes along, such as the animation curves of a deleted
        node. The plugs they drove keep the values they gave. Also removes
        faces of meshes with no history."""
        args, flags = self._read_selected("delete", args, flags)
        if not args and not flags.get("all"):
            log.warning("Nothing is selected. Select objects or components to delete.")
        if not flags:
            faces, args = polygon_edits.faces_named(self._node_names(), args)
            if faces:
                args = node_removal.beside_faces(self._node_names(), args)
                changes = []
                for words in faces.values():
                    changes.append(
                        polygon_edits.without_faces(self._connections(), words)
                    )
                self.select(*chain(*faces.values()), deselect=True)
                for change in changes:
                    change()
                if not args:
                    return
            args = layer_edits.emptied(self._node_names(), self._connections, args)
        # The connections left keep the elements they had, as in Maya
        node_removal.delete(self._scene, self._connections(), args, flags)

    def parent(self, *args: Any, **flags: Any) -> list[str] | None:
        """Move nodes under the last one named, or under the world with
        `world`, and return their new names. Without `relative` Maya keeps
        the place of a node by changing its values, which is handled where
        no parent moves it."""
        names = self._node_names()
        args, flags = self._read("parent", args, flags)
        if flags.get("absolute") and flags.get("relative"):
            raise RuntimeError(CONFLICTING)
        alone = flags.get("world") or flags.get("removeObject")
        args = self._to_parent(args, 1 if alone else 2)
        if flags.get("removeObject"):
            node_edits.unparent(self._scene, args, flags, self._connections)
            self._selection.take()
            return None
        if flags.get("addObject"):
            added = duplicate.add_parent(self._scene, self._connections(), args, flags)
            if not added:
                return None
            # Maya selects the new instances and names them by their new paths
            self._selection.take_paths(*added)
            return [names.name(node, path) for node, path in added]
        moved = node_edits.parent(self._scene, names, args, flags, self._connections)
        if moved is None:
            return None
        # Maya selects the nodes it moved
        self._selection.take(*moved)
        return [names.name(node) for node in moved]

    def _to_parent(self, args: tuple[Any, ...], least: int) -> tuple[Any, ...]:
        """The names of the DAG nodes `parent` is given, once each, then of
        those selected when it is given fewer than it needs."""
        names = self._node_names()
        found: list[str] = []
        passed = False
        given = strings(args)
        for words in (given, self._selection.texts(names)):
            if len(found) >= least:
                break
            if passed and least > 1 and not found:
                # Nothing given could be moved
                break
            taken, others = component_sets.dag_objects(names, self._connections, words)
            passed = passed or others
            for node, path in taken:
                name = names.name(node, path)
                if name not in found:
                    found.append(name)
        if passed:
            log.warning("Cannot parent components or objects in the underworld.")
        if len(found) < least:
            raise RuntimeError(NOT_ENOUGH)
        return tuple(found)

    def group(self, *args: Any, **flags: Any) -> str:
        """Group the nodes, or what is selected, under a transform named
        `name` or `group1`, with its pivots at the center of their box, and
        select it. With `empty`, a transform named `null1`."""
        args, flags = self._read("group", args, flags)
        names = self._node_names()
        if args:
            args = nodes.spread(names, args)
        elif not flags.get("empty"):
            # Plugs and components selected are passed over
            args = tuple(w for w in self._selection.texts(names) if "." not in w)
        node = display.group(names, self._connections, args, flags)
        self._selection.take(node)
        return names.name(node)

    def spaceLocator(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A locator, its transform named `name` or `locator1`, its shape at
        `position`, and select it."""
        args, flags = self._read("spaceLocator", args, flags)
        names = self._node_names()
        node = display.space_locator(names, self._connections, args, flags)
        self._selection.take(node)
        return [names.name(node)]

    def hide(self, *args: Any, **flags: Any) -> None:
        """Hide nodes, or with `all` every node under the world. What is
        hidden is no longer selected."""
        selected = not args
        args, flags = self._read_selected("hide", args, flags)
        names = self._node_names()
        if not flags.get("allObjects"):
            display.check_no_faces(names, self._connections, args)
        hidden = display.hide(names, self._connections(), args, flags)
        if flags.get("allObjects"):
            self._selection.take()
        else:
            self._selection.drop(hidden, selected)

    def showHidden(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Show nodes, with `above` their parents too, or with `all` every
        DAG node."""
        args, flags = self._read_selected("showHidden", args, flags)
        display.show_hidden(self._node_names(), self._connections(), args, flags)

    def createDisplayLayer(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """A display layer of the nodes given or selected and what is under
        them, of none with `empty`, of the nodes alone with `noRecurse`."""
        args, flags = self._read("createDisplayLayer", args, flags)
        names = self._node_names()
        if not flags.get("empty"):
            args = self._or_selected(args)
        layer = display.create_display_layer(names, self._connections, args, flags)
        return names.name(layer)

    def editDisplayLayerMembers(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Put nodes and what is under them in a layer and give how many
        moved, the default layer taking them out of theirs. With `query`,
        the members of a layer."""
        args, flags = self._read("editDisplayLayerMembers", args, flags)
        names = self._node_names()
        args = nodes.spread(names, args)
        return display.edit_display_layer_members(
            names, self._connections(), args, flags
        )

    def pointPosition(self, *args: Any, **flags: Any) -> list[float]:  # noqa: N802
        """Where a point of a shape is, in the world or with `local` in the
        shape's own space, from the points and tweaks the file stores."""
        args, flags = self._read("pointPosition", args, flags)
        return components.point_position(self._connections(), args, flags)

    def exactWorldBoundingBox(self, *args: Any, **flags: Any) -> list[float]:  # noqa: N802
        """The world box of the points of the shapes at or under the nodes."""
        args, flags = self._read_selected("exactWorldBoundingBox", args, flags)
        return boxes.exact_world_bounding_box(self._connections(), args, flags)

    def polyEvaluate(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The counts, boxes, shells and areas of a mesh, from its topology,
        which deformers keep from the original shape."""
        args, flags = self._read("polyEvaluate", args, flags)
        names = self._node_names()
        selected = self._selection.texts(names)
        args = nodes.spread(names, args)
        return mesh_queries.poly_evaluate(self._connections(), selected, args, flags)

    def polyInfo(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The vertices of the faces or the edges of a mesh, as text, or the
        parts of meshes that are not manifold."""
        args, flags = self._read_selected("polyInfo", args, flags)
        if any(flags.get(flag) for flag in mesh_walks.BROKEN):
            return mesh_walks.broken_parts(self._connections(), args, flags)
        return mesh_queries.poly_info(self._connections(), args, flags)

    def filterExpand(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The objects and components given or selected of the kinds the
        `selectionMask` names, components one by one unless `expand` is off."""
        args, flags = self._read_selected("filterExpand", args, flags)
        return components.filter_expand(self._connections(), args, flags)

    def polyListComponentConversion(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Mesh components turned into vertices, edges, faces or UVs."""
        args, flags = self._read_selected("polyListComponentConversion", args, flags)
        return mesh_queries.component_conversion(self._connections(), args, flags)

    def polyColorSet(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the colour sets of a mesh and the current one."""
        args, flags = self._read_selected("polyColorSet", args, flags)
        if not flags.get("query"):
            return mesh_edits.color_set_edit(self._connections(), args, flags)
        return mesh_queries.color_set(self._connections(), args, flags)

    def polyUVSet(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the UV sets of a mesh and the current one."""
        args, flags = self._read_selected("polyUVSet", args, flags)
        if not flags.get("query"):
            return mesh_edits.uv_set_edit(self._connections(), args, flags)
        return mesh_queries.uv_set(self._connections(), args, flags)

    def polyEditUV(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Move, turn and scale the UVs of a mesh with no history, or with
        `query` where they are."""
        args, flags = self._read_selected("polyEditUV", args, flags)
        return mesh_edits.edit_uv(self._connections(), args, flags)

    def polyMoveVertex(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Push the vertices of a mesh with no history along their normals by
        `localTranslateZ`, or `scale` them in the world, its tweaks put into
        its points. Needs `constructionHistory` off."""
        self._edit_mesh("polyMoveVertex", mesh_edits.move_vertex, args, flags)

    def _edit_mesh(
        self,
        command: str,
        edit: Callable[..., mesh_edits.Left],
        args: tuple[Any, ...],
        flags: dict[str, Any],
    ) -> None:
        """Run a polygon command, and select what it leaves of the mesh in
        place of its other components."""
        args, flags = self._read_selected(command, args, flags)
        left = edit(self._connections(), args, flags)
        self._selection.drop_parts(left.node)
        self._selection.take_parts(*left)

    def _make(
        self,
        command: str,
        make: Callable[..., list[str]],
        args: tuple[Any, ...],
        flags: dict[str, Any],
    ) -> list[str]:
        """Run a command that makes nodes, and select them."""
        args, flags = self._read_selected(command, args, flags)
        made = make(self._connections(), args, flags)
        self.select(made)
        return made

    def _change_curve(
        self,
        command: str,
        change: Callable[..., tuple[list[str], bool]],
        args: tuple[Any, ...],
        flags: dict[str, Any],
    ) -> list[str]:
        """Run a command that changes a curve or a surface, or makes another.
        Nothing stays selected when it changes one."""
        args, flags = self._read_selected(command, args, flags)
        found, changed = change(self._connections(), args, flags)
        self.select(found, clear=changed)
        return found

    def polySelect(self, *args: Any, **flags: Any) -> list[Any] | None:  # noqa: N802
        """Select edges of the first mesh given by `edgeLoop`, `edgeRing`,
        `edgeBorder`, `edgeLoopOrBorder`, a path between two of them or
        `shortestEdgePath` between two vertices, and faces by
        `extendToShell`. Returns their numbers, or their names with
        `asSelectString`."""
        args, flags = self._read_selected("polySelect", args, flags)
        walked = mesh_walks.walk(self._connections(), args, flags)
        if not (flags.get("query") or flags.get("noSelection")):
            how = [flag for flag in mesh_walks.CHANGES if flags.get(flag)]
            if flags.get("shortestEdgePath") is not None:
                how = ["add"]
            elif not walked.texts and how in ([], ["replace"]):
                how = ["clear"]
            self.select(walked.texts, **dict.fromkeys(how, True))
        return walked.answer

    def polySelectSp(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Select the loops of edges or vertices, or the rings of edges with
        `ring`, that go through the components given."""
        args, flags = self._read_selected("polySelectSp", args, flags)
        found = mesh_walks.walk_components(self._connections(), args, flags)
        if not flags.get("query"):
            self.select(found, clear=not found)
        return found or None

    def polySelectConstraint(self, **flags: Any) -> None:  # noqa: N802
        """Select the components of the meshes selected that are as asked,
        with `mode` 3. The rest is kept for the next call."""
        flags = self._flags("polySelectConstraint", flags)
        words = self._selection.texts(self._node_names())
        found = self._picking.run(self._connections(), words, flags)
        if found is not None:
            self.select(found, clear=not found)

    def polyDelFacet(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Remove faces of a mesh with no history. Needs
        `constructionHistory` off, as the other polygon commands."""
        self._edit_mesh("polyDelFacet", polygon_edits.delete_faces, args, flags)

    def polyMergeVertex(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Merge the vertices of a mesh no further than `distance` from one
        another."""
        self._edit_mesh("polyMergeVertex", polygon_edits.merge_vertices, args, flags)

    def polyMergeUV(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Merge the UVs of each vertex nearer than `distance`."""
        self._edit_mesh("polyMergeUV", polygon_edits.merge_uvs, args, flags)

    def polyNormal(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Turn faces over, with `normalMode` 0 or none."""
        self._edit_mesh("polyNormal", polygon_edits.reverse, args, flags)

    def polyNormalPerVertex(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the normals at the corners of vertices and which
        are locked. Else unlock them with `unFreezeNormal`."""
        args, flags = self._read_selected("polyNormalPerVertex", args, flags)
        return polygon_edits.normal_per_vertex(self._connections(), args, flags)

    def polySoftEdge(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Make edges soft where their faces turn by `angle` or less, hard
        elsewhere."""
        self._edit_mesh("polySoftEdge", polygon_edits.soften_edges, args, flags)

    def polyExtrudeFacet(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Push faces of a mesh with no history along their normals, new faces
        around them."""
        self._edit_mesh("polyExtrudeFacet", polygon_edits.extrude_faces, args, flags)

    def polyExtrudeEdge(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Add faces that grow from edges of a mesh with no history."""
        self._edit_mesh("polyExtrudeEdge", polygon_edits.extrude_edges, args, flags)

    def polySmooth(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Divide the faces of a mesh with no history and smooth it."""
        self._edit_mesh("polySmooth", polygon_edits.smooth, args, flags)

    def polyPlanarProjection(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Lay the UVs of faces out as seen along the axis `mapDirection`
        names."""
        edit = partial(mesh_maps.planar_projection, self._selection.entries())
        self._edit_mesh("polyPlanarProjection", edit, args, flags)

    def polyProjection(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Lay the UVs of faces out with `type` Planar, their proportions kept
        with `keepImageRatio`."""
        edit = partial(mesh_maps.projection, self._selection.entries())
        self._edit_mesh("polyProjection", edit, args, flags)

    def polyForceUV(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Spread each face named on the whole UV space with `unitize`."""
        args, flags = self._read_selected("polyForceUV", args, flags)
        mesh_maps.force_uv(self._connections(), args, flags)

    def polyTransfer(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Give a mesh the UV sets of `alternateObject` with `uvSets`."""
        args, flags = self._read_selected("polyTransfer", args, flags)
        mesh_maps.transfer(self._connections(), args, flags)

    def transferAttributes(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Give the last mesh named the points, the UVs, the normals or the
        colours of the others, by a node that stays in its history."""
        args, flags = self._read_selected("transferAttributes", args, flags)
        names = self._node_names()
        return transfers.transfer_attributes(names, self._connections, args, flags)

    def polyHole(self, *args: Any, **flags: Any) -> list[int] | None:  # noqa: N802
        """Make faces holes, or whole again with `assignHole` off. With
        `query`, the numbers of the faces that are."""
        args, flags = self._read_selected("polyHole", args, flags)
        return mesh_maps.hole(self._connections(), args, flags)

    def polyCompare(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """What differs between two meshes, as a sum of bits. 0 when they are
        the same."""
        args, flags = self._read_selected("polyCompare", args, flags)
        return mesh_maps.compare(self._connections(), args, flags)

    def polyTriangulate(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Cut the quads of a mesh in triangles."""
        self._edit_mesh("polyTriangulate", polygon_edits.triangulate, args, flags)

    def polyUnite(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Make one mesh of several with no history, in place of them."""
        return self._make("polyUnite", polygon_edits.unite, args, flags)

    def polySeparate(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Make a mesh of each piece of a mesh with no history, in place of
        it."""
        return self._make("polySeparate", polygon_edits.separate, args, flags)

    def polyCreateFacet(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Make a mesh of one face from its points."""
        args, flags = self._read("polyCreateFacet", args, flags)
        made = [polygon_edits.create_facet(self._connections(), args, flags)]
        self.select(made)
        return made

    def xform(self, *args: Any, **flags: Any) -> Any:
        """With `query`, where a transform is in its parent, or in the world
        with `worldSpace`, its translation, rotation, scale, shear, pivots,
        rotate order or matrix. Else set its translation, rotation, scale,
        matrix or rotate order, in the world with `worldSpace`. Matrices are
        in centimetres, as Maya gives them."""
        args, flags = self._read("xform", args, flags)
        return placing.xform(self._connections(), self._selection, args, flags)

    def move(self, *args: Any, **flags: Any) -> None:
        """Move transforms to a place in the world, or by an offset with
        `relative`, one axis with `moveX`, `moveY` or `moveZ`."""
        self._transform("move", args, flags)

    def rotate(self, *args: Any, **flags: Any) -> None:
        """Set the rotation of transforms, or turn them further with
        `relative`, about the world's axes with `worldSpace`."""
        self._transform("rotate", args, flags)

    def scale(self, *args: Any, **flags: Any) -> None:
        """Set the scale of transforms, or multiply it with `relative`."""
        self._transform("scale", args, flags)

    def _transform(
        self, command: str, args: tuple[Any, ...], flags: dict[str, Any]
    ) -> None:
        args, flags = self._read(command, args, flags)
        placing.change(command, self._connections(), self._selection, args, flags)

    def rename(self, *args: Any, **flags: Any) -> str:
        """Rename a node and return its new name. As in Maya, a name a
        sibling has gets the next free number, characters names cannot have
        become `_`, and the shapes of a transform follow unless
        `ignoreShape` is asked."""
        flags = self._flags("rename", flags)
        names = self._node_names()
        words = strings(args)
        first = self._selection.text(names, 0) if len(words) == 1 else None
        if first is not None:
            # The new name of the node selected first
            args = (first, words[0])
        node = edits.rename(self._scene, names, args, flags, self._name_locked)
        if first is not None:
            self._selection.put_last(node)
        if node.type == "animLayer":
            layer_edits.follow_name(self._connections(), node)
        return names.name(node, node.path if node.is_dag else node.name)

    def lockNode(self, *args: Any, **flags: Any) -> list[bool] | None:  # noqa: N802
        """Lock nodes, or unlock them with `lock=False`. With `query`,
        whether they are locked."""
        args, flags = self._read("lockNode", args, flags)
        names = self._node_names()
        args = self._or_selected(args)
        if flags.pop("query", False):
            return nodes.lock_node(names, args, flags, self._name_locked)
        edits.lock_node(names, args, flags, self._name_locked)
        return None

    def listRelatives(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The children of DAG nodes, or their parents, shapes or descendants.
        `None` when there is none, as in Maya."""
        args, flags = self._read("listRelatives", args, flags)
        names = self._node_names()
        if args:
            args = nodes.spread(names, args)
        else:
            args = tuple(self._selection.texts(names, once=True))

        def members(holder: Node) -> tuple[list[Named], list[Named]]:
            return component_sets.dag_members(self._connections(), holder)

        return nodes.list_relatives(names, args, flags, members)

    def listConnections(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The nodes connected to nodes or plugs, or with `plugs` the plugs.
        A shape goes by its transform unless `shapes` is set. `None` when
        nothing is connected, as in Maya."""
        args, flags = self._read("listConnections", args, flags)
        names = self._node_names()
        given = strings(self._or_selected(args))
        words = given
        if any(components.is_component(names, word) for word in given):
            words = components.point_plugs(self._connections(), given)
        return connections.list_connections(self._connections(), tuple(words), flags)

    def connectionInfo(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Whether a plug is a source or a destination, and the plugs at the
        other end of its connections."""
        args, flags = self._read("connectionInfo", args, flags)
        return connections.connection_info(self._connections(), args, flags)

    def isConnected(self, *args: Any, **flags: Any) -> bool:  # noqa: N802
        """Whether the first plug is connected to the second."""
        args, flags = self._read("isConnected", args, flags)
        return connections.is_connected(self._connections(), args, flags)

    def getAttr(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The value of a plug in the scene's units, or with `lock`,
        `keyable`, `channelBox`, `settable`, `type` or `asString` what the
        flag asks of it. A connected plug gives the value of the plug that
        drives it, unless Maya computes that one. As in Maya, data that is
        neither numbers nor text, as a mesh or an `Int64Array`, gives `None`."""
        flags = self._flags("getAttr", flags)
        return point_edits.get_attr(self._connections(), args, flags)

    def keyframe(self, *args: Any, **flags: Any) -> Any:
        """With `query`, the times, inputs, values, indices, breakdowns or
        count of the keys of curves, or with `eval` their value at a time.
        Names a curve, a plug a curve drives, or a node one curve drives."""
        args, flags = self._read("keyframe", args, flags)
        if flags.get("selected") and not flags.get("query"):
            raise RuntimeError("Invalid flag combination")
        args, flags = self._keys_asked("keyframe: ", args, flags)
        if flags.get("query"):
            return curves.keyframe_query(self._connections(), args, flags)
        return key_edits.keyframe_edit(self._connections(), args, flags)

    def keyTangent(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the tangent types, tangents, angles, weights and
        locks of the keys of curves, as Maya gives them for each type."""
        args, flags = self._read("keyTangent", args, flags)
        if flags.get("global"):
            return self._new_tangents.run(flags)
        args, flags = self._keys_asked("keyTangent: ", args, flags)
        if not flags.get("query"):
            new = self._new_tangents.codes
            return key_edits.key_tangent_edit(self._connections(), args, flags, new)
        return curves.key_tangent_query(self._connections(), args, flags)

    def setKeyframe(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Key plugs, at the current time unless `time` is given, with their
        value then unless `value` is. A plug no curve drives gets a curve
        named after it. Returns how many plugs got a key."""
        args, flags = self._read("setKeyframe", args, flags)
        names = self._node_names()
        args = self._or_selected_keys(args)
        new = self._new_tangents.codes
        return key_edits.set_keyframe(names, self._connections, args, flags, new)

    def bakeResults(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Key plugs over a `time` range with the values they get, on curves
        that replace what drove them. Returns how many plugs."""
        args, flags = self._read("bakeResults", args, flags)
        names = self._node_names()
        if not args and self._selection.keys.curves():
            # A bake always takes a time
            self._keys_asked("", args, dict(flags, animation=None))
        args = self._or_selected_keys(args)
        new = self._new_tangents.codes
        return key_edits.bake_results(names, self._connections, args, flags, new)

    def cutKey(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Remove the keys `time`, `float` or `index` pick, all of them by
        default, and keep them for `pasteKey` unless `clear`. A curve left
        with no key is deleted."""
        args, flags = self._read("cutKey", args, flags)
        args, flags = self._keys_asked("cutKey: ", args, flags)
        clips = self._clips
        if not flags.get("clear") and flags.get("option") in (None, "keys", "curve"):
            clips = key_copies.copied(self._connections(), args, flags)
        count = key_edits.cut_key(self._scene, self._connections, args, flags)
        self._clips = clips
        return count

    def copyKey(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Keep the keys `time`, `float` or `index` pick for `pasteKey`, or
        with `option` `curve` that part of the curves. Returns how many
        curves."""
        args, flags = self._read("copyKey", args, flags)
        args, flags = self._keys_asked("copyKey: ", args, flags)
        self._clips = key_copies.copy_key(self._connections(), args, flags)
        clips = [clip for own in self._clips for clip in own]
        return len([clip for clip in clips if clip.rows])

    def pasteKey(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Paste the keys copied on curves, plugs or nodes, with `option`
        `insert`, `replace`, `replaceCompletely` or `merge`. Returns how many
        plugs."""
        args, flags = self._read("pasteKey", args, flags)
        args, flags = self._keys_asked("", args, flags)
        if flags.pop("selected", None):
            raise NotImplementedError("pasteKey on the curves of the keys selected")
        names = self._node_names()
        return key_copies.paste_key(names, self._connections, self._clips, args, flags)

    def selectKey(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Select the keys `time`, `float` or `index` pick, which key commands
        given no name then act on. `clear` selects none."""
        args, flags = self._read("selectKey", args, flags)
        curves.check_ranges("selectKey: ", flags)
        selected = self._selection.keys
        if not args and selected.curves() and not flags.get("clear"):
            raise NotImplementedError("selectKey of the keys selected")
        args = self._or_selected_keys(args)
        args = component_sets.without_points(self._connections, args)
        return key_copies.select_key(self._connections(), selected, args, flags)

    def setDrivenKeyframe(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Key plugs on curves `currentDriver` drives, at `driverValue` or
        the driver's value, with `value` or the plug's value. The curves of
        several drivers add up. With `query`, the `driver`, `currentDriver`
        or `driven` plugs."""
        args, flags = self._read("setDrivenKeyframe", args, flags)
        names = self._node_names()
        args = self._or_selected_keys(args)
        if flags.get("query"):
            wiring = self._connections()
            return key_edits.driven_keyframe_query(wiring, args, flags)
        new = self._new_tangents.codes
        return key_edits.set_driven_keyframe(names, self._connections, args, flags, new)

    def setInfinity(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Set the infinity types of curves, or with `query` give them."""
        args, flags = self._read("setInfinity", args, flags)
        args, _ = self._keys_asked("", args, {})
        return key_edits.set_infinity(self._connections(), args, flags)

    def playbackOptions(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The playback range the file sets, `minTime`, `maxTime`,
        `animationStartTime` and `animationEndTime`, given with `query` or
        set."""
        flags = self._flags("playbackOptions", flags)
        return scenes.playback_options(self._node_names(), self._playback, args, flags)

    def findKeyframe(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The time of the `first`, `last`, `next` or `previous` key of a
        curve, next and previous from the time the file was saved at."""
        args, flags = self._read("findKeyframe", args, flags)
        args, _ = self._keys_asked("", args, {})
        return curves.find_keyframe(self._connections(), args, flags)

    def listAttr(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The attributes of nodes by long name, or those `userDefined`,
        `keyable`, `locked` or `channelBox` pick. `None` when there is none."""
        args, flags = self._read_selected("listAttr", args, flags)
        return attributes.list_attr(self._node_names(), args, flags, self._connections)

    def attributeQuery(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """What the node type or the file's `addAttr` says of an attribute
        of `node`, its names, type, parent, children, default and limits."""
        flags = self._flags("attributeQuery", flags)
        return attributes.attribute_query(self._node_names(), args, flags)

    def referenceQuery(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """What the scene knows of a reference, named by its reference node,
        its file or one of its nodes. Its file, its reference node, its
        namespace, its nodes and the edits made on it."""
        flags = self._flags("referenceQuery", flags)
        return references.reference_query(self._node_names(), args, flags)

    def sets(self, *args: Any, **flags: Any) -> Any:
        """Make a set named `name` of the nodes given, or of what is
        selected, a shading group with `renderable`. With `addElement`,
        `remove` or `forceElement` change the members of a set, with
        `query` list them, `None` when there is none. Members are nodes or
        components."""
        args, flags = self._read("sets", args, flags)
        if not flags.get("query"):
            args = self._or_selected(args)
        return set_edits.sets(self._connections(), args, flags)

    def file(self, *args: Any, **flags: Any) -> Any:
        """With `query`, the path of the scene (`sceneName`), its file type
        (`type`) or the files it references (`reference`), and for a
        referenced file its `namespace` or its `referenceNode`. With
        `reference`, reference a file. `loadReference`, `unloadReference`,
        `removeReference`, `importReference` and `cleanReference` do what
        they say to a reference, named by its node or its file.
        `exportSelected` writes the nodes selected and what they need to
        another file, `exportAll` the whole scene."""
        flags = self._flags("file", flags)
        names = self._node_names()
        if flags.get("query"):
            return scenes.file(names, args, flags)
        files = reference_files.ReferenceFiles(
            self._scene,
            names,
            self._connections,
            self._selection,
        )
        return files.run(args, flags)

    def filePathEditor(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the folders of the files the scene reads with
        `listDirectories`, and those of a folder with `listFiles`. With
        `replaceString`, change text in the paths of plugs or references."""
        flags = self._flags("filePathEditor", flags)

        def repath(node: str, path: str) -> None:
            try:
                self.file(path, loadReference=node)
            except RuntimeError:
                # The reference takes a file that is missing, logged, and
                # stays unloaded
                pass

        return file_paths.file_path_editor(
            self._node_names(), self._connections(), args, flags, repath
        )

    def fileInfo(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Store a value for a key, or with `remove` drop a key. With
        `query`, the keys and values in turn, or the value of one key."""
        flags = self._flags("fileInfo", flags)
        if flags.pop("query", False):
            return scenes.file_info(self._scene, args, flags)
        edits.file_info(self._scene, args, flags)
        return None

    def currentTime(self, *args: Any, **flags: Any) -> float:  # noqa: N802
        """The time of the scene in its time unit, given with `query` or
        set."""
        flags = self._flags("currentTime", flags)
        return scenes.current_time(self._connections(), args, flags)

    def currentUnit(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """With `query`, the linear, angle or time unit of the scene."""
        flags = self._flags("currentUnit", flags)
        return scenes.current_unit(self._scene, args, flags)

    # Commands about Maya's session, as a batch session that read the file

    def warning(self, *args: Any, **flags: Any) -> None:
        """Log a warning."""
        session.warning(args, self._flags("warning", flags))

    def error(self, *args: Any, **flags: Any) -> None:
        """Raise `RuntimeError` with the message, as Maya does."""
        session.error(args, self._flags("error", flags))

    def undoInfo(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Undo chunks change nothing, a file has no undo."""
        return session.undo_info(self._scene, args, self._flags("undoInfo", flags))

    def renameAttr(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Rename an attribute a node's file adds."""
        flags = self._flags("renameAttr", flags)
        return edits.rename_attr(self._scene, self._node_names(), args, flags)

    def aliasAttr(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Give a plug an alias, or with `remove` take one away. With
        `query`, the aliases of a node or the alias of a plug."""
        flags = self._flags("aliasAttr", flags)
        return edits.alias_attr(self._scene, self._connections(), args, flags)

    def removeMultiInstance(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Remove an element of a multi, with `break` its connections."""
        flags = self._flags("removeMultiInstance", flags)
        edits.remove_multi_instance(self._scene, self._connections(), args, flags)

    def undo(self, *args: Any, **flags: Any) -> None:
        """Refused, edits of a file are not undone."""
        self._flags("undo", flags)
        raise NotImplementedError("undo")

    def redo(self, *args: Any, **flags: Any) -> None:
        """`RuntimeError`, nothing is ever undone."""
        session.redo(args, self._flags("redo", flags))

    def flushUndo(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Nothing to flush."""
        check_flags("flushUndo", self._flags("flushUndo", flags), ())

    def loadPlugin(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Mark plugins loaded for `pluginInfo`, the names loaded now."""
        return self._plugins.load(args, self._flags("loadPlugin", flags))

    def matchTransform(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Put nodes where the last node is in the world, or only match its
        `position`, `rotation`, `scale` or `pivots`."""
        args, flags = self._read("matchTransform", args, flags)
        wiring, args = self._connections(), self._or_selected(args)
        constraints.match_transform(wiring, args, flags)

    def listSets(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The sets an `object` is a member of, the shading groups with
        `type` 1."""
        flags = self._flags("listSets", flags)
        names = self._node_names()
        return set_edits.list_sets(names, self._connections, args, flags)

    def unloadPlugin(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Mark plugins `loadPlugin` added unloaded."""
        return self._plugins.unload(args, self._flags("unloadPlugin", flags))

    def animLayer(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Makes an animation layer, or with `edit` changes its settings,
        gives it plugs or takes some out. With `query`, the layers, the plugs
        and blend nodes of one, its settings, the layers of a plug and the
        curve a layer gives it."""
        flags = self._flags("animLayer", flags)

        def selected() -> list[Node]:
            return [entry.node for entry in self._selection.entries()]

        names = self._node_names()
        return layer_edits.edit_layers(names, self._connections, args, flags, selected)

    def listCameras(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """The camera transforms by name, of a kind with `perspective` or
        `orthographic`."""
        flags = self._flags("listCameras", flags)
        return rig.list_cameras(self._connections(), args, flags)

    def autoKeyframe(self, *args: Any, **flags: Any) -> bool:  # noqa: N802
        """Whether Maya's tools key what they change, off at first."""
        return self._auto_keyframe.run(args, self._flags("autoKeyframe", flags))

    def refresh(self, *args: Any, **flags: Any) -> None:
        """Nothing to draw."""
        handled = ("force", "currentView", "suspend")
        check_flags("refresh", self._flags("refresh", flags), handled)

    def evaluationManager(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The evaluation mode, off as in a batch session."""
        flags = self._flags("evaluationManager", flags)
        return self._evaluation.manager(args, flags)

    def cycleCheck(self, *args: Any, **flags: Any) -> bool:  # noqa: N802
        """Whether Maya warns of cycles, with `evaluation`."""
        return self._evaluation.cycle_check(args, self._flags("cycleCheck", flags))

    def referenceEdit(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Drop the edits the file holds for a reference with `removeEdits`
        and `successfulEdits`, those of a reference node, a node or a plug,
        of one `editCommand` or of all."""
        flags = self._flags("referenceEdit", flags)
        names = self._node_names()
        edit_removal.reference_edit(names, self._connections, args, flags)

    def reference(self, *args: Any, **flags: Any) -> Any:
        """Whether a node comes from a reference, with `isNodeReferenced`."""
        args, flags = self._read("reference", args, flags)
        names = self._node_names()
        return references.is_node_referenced(names, self._or_selected(args), flags)

    def pickWalk(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Select the node above, below or beside a node, with `direction`."""
        args, flags = self._read("pickWalk", args, flags)
        names = self._node_names()
        return selection.pick_walk(
            names, self._selection, self._or_selected(args), flags
        )

    def objectCenter(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The center of the world bounding box of a node."""
        args, flags = self._read("objectCenter", args, flags)
        return boxes.object_center(self._connections(), self._or_selected(args), flags)

    def scaleKey(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Scale keys in value, mirror them in time, or fit a range of them
        between `newStartTime` and `newEndTime`."""
        args, flags = self._read("scaleKey", args, flags)
        args, flags = self._keys_asked("scaleKey: ", args, flags)
        return key_edits.scale_key(self._connections(), args, flags)

    def filterCurve(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Take the jumps out of keyed rotations, the `euler` filter, or leave
        out the keys a curve does without, `simplify`, in the range `startTime`
        and `endTime` give. Other filters are refused."""
        args, flags = self._read("filterCurve", args, flags)
        args = self._or_selected_keys(args)
        new = self._new_tangents.codes
        return curve_filters.filter_curve(self._connections(), args, flags, new)

    def _light(self, command: str, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        flags = self._flags(command, flags)
        wiring = self._connections()
        if flags.get("query") or flags.get("edit"):
            return set_edits.light_values(command, wiring, args, flags)
        shape, holder = set_edits.make_light(command, wiring, args, flags)
        # The transform takes the name, its shape follows as with `rename`,
        # in a namespace the command makes when the scene lacks it
        names = self._node_names()
        if flags.get("name") is not None:
            spaces.make_for(names, str(flags["name"]))
            self.rename(names.name(holder), flags["name"])
        self._selection.take(holder)
        return self._node_names().name(shape)

    def directionalLight(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Make a directional light, or read or set its `intensity` and `rgb`."""
        return self._light("directionalLight", args, flags)

    def ambientLight(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Make an ambient light, or read or set its values."""
        return self._light("ambientLight", args, flags)

    def pointLight(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Make a point light, or read or set its values."""
        return self._light("pointLight", args, flags)

    def spotLight(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Make a spot light, or read or set its values."""
        return self._light("spotLight", args, flags)

    def help(self, *args: Any, **flags: Any) -> Any:
        """`popupMode` of Maya's help, which changes nothing here."""
        return self._interface.help(args, self._flags("help", flags))

    def displayPref(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """`materialLoadingMode` of the viewport, which changes nothing here."""
        return self._interface.display_pref(args, self._flags("displayPref", flags))

    def upAxis(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The axis that points up, `y` at first, which no file keeps."""
        return self._interface.up_axis(args, self._flags("upAxis", flags))

    def selectMode(self, *args: Any, **flags: Any) -> bool:  # noqa: N802
        """Whether tools select objects or components, neither in a batch
        session."""
        return session.select_mode(args, self._flags("selectMode", flags))

    def selectPref(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """`trackSelectionOrder` and `selectTypeChangeAffectsActive`, which
        only Maya's tools read."""
        return self._interface.select_pref(args, self._flags("selectPref", flags))

    def convertUnit(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """A length or an angle given in `fromUnit` as text in `toUnit`, the
        units of the scene for those not given."""
        flags = self._flags("convertUnit", flags)
        return scenes.convert_unit(self._scene, args, flags)

    def sound(self, *args: Any, **flags: Any) -> Any:
        """Make an `audio` node from `file`, `offset` and `name`. With `edit`,
        its `file`, `offset`, `sourceStart`, `sourceEnd`, `endTime`, `mute`
        and `name`. With `query`, one of them or its `length` in frames."""
        args, flags = self._read("sound", args, flags)
        return sounds.sound(
            self._node_names(), self._connections, args, flags, self._name_locked
        )

    def internalVar(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """`userTmpDir`, the folder of temporary files."""
        return session.internal_var(args, self._flags("internalVar", flags))

    def hilite(self, *args: Any, **flags: Any) -> None:
        """Mark nodes as hilited, with `replace`, `toggle` and `unHilite`.
        `ls -hilite` lists them."""
        args, flags = self._read("hilite", args, flags)
        names = self._node_names()
        self._hilited.run(names, self._or_selected(args), flags, self._selection)

    def editRenderLayerGlobals(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The current render layer with `currentRenderLayer`, the default
        one."""
        flags = self._flags("editRenderLayerGlobals", flags)
        return scenes.render_layer_globals(self._node_names(), flags)

    def colorManagementPrefs(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """How the scene manages colours, from `defaultColorMgtGlobals`. An
        edit turns colour management or the output transform on or off."""
        flags = self._flags("colorManagementPrefs", flags)
        return scenes.color_management_prefs(self.getAttr, self.setAttr, flags)

    def displaySmoothness(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Show meshes rough to fine with `polygonObject` 1 to 3, those at
        or under the nodes."""
        args, flags = self._read("displaySmoothness", args, flags)
        return display.display_smoothness(
            self._node_names(),
            self._connections,
            self._or_selected(args),
            flags,
            self._smoothness,
        )

    def dgdirty(self, *args: Any, **flags: Any) -> None:
        """Compute what the nodes drive again, or with `allPlugs` everything,
        which drops the values set on driven plugs."""
        args, flags = self._read("dgdirty", args, flags)
        scenes.dirty(self._node_names(), self._connections(), args, flags)

    def evalDeferred(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Call a callable at once."""
        session.eval_deferred(args, self._flags("evalDeferred", flags))

    def about(self, *args: Any, **flags: Any) -> Any:
        """With `version`, the Maya the file was saved with, with `batch`
        True."""
        return session.about(self._scene, args, self._flags("about", flags))

    def optionVar(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Preferences of the session, none at first, an unknown one 0."""
        return self._preferences.option_var(args, self._flags("optionVar", flags))

    def pluginInfo(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the plugins the file requires, loaded, and their
        versions."""
        return session.plugin_info(
            self._plugins, args, self._flags("pluginInfo", flags)
        )

    # Queries of rigs

    def skinCluster(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the influences, geometry and settings of a skin
        cluster, named or found in the history of a geometry."""
        args, flags = self._read("skinCluster", args, flags)
        if not flags.get("edit") and not flags.get("query"):
            joint, made = skin_edits.bind(
                self._node_names(), self._connections, args, flags
            )
            self._selection.take(joint)
            return made
        args = self._or_selected(args)
        if flags.get("edit") and (
            flags.get("unbind") or flags.get("unbindKeepHistory")
        ):
            skin_edits.unbind(self._node_names(), self._connections, args, flags)
            return None
        if flags.get("edit"):
            moved = skin_edits.influenced(self._connections(), args, flags)
            skin_edits.skin_cluster_edit(self._connections(), args, flags)
            if flags.get("selectInfluenceVerts") is not None:
                kept: list[str] = []
                if flags.get("addToSelection"):
                    kept = self._selection.texts(self._node_names())
                self.select(clear=True)
                # The vertices come before what was selected
                for words in (moved, kept):
                    if words:
                        self.select(words, add=True, noExpand=True)
            joined = flags.get("addInfluence")
            if joined:
                self.select(clear=True)
                if isinstance(joined, str):
                    self.select(joined)
            return None
        return rig.skin_cluster(self._connections(), args, flags)

    def skinPercent(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the weights of a vertex, for every influence with
        `value` or for one `transform`."""
        flags = self._flags("skinPercent", flags)
        words = strings(args)
        if not words:
            raise RuntimeError("Need skin cluster node name.")
        if len(words) == 1:
            words += self._selection.texts(self._node_names())
            if len(words) == 1:
                raise RuntimeError("No objects found.")
        args = tuple(words)
        if flags.get("query"):
            return rig.skin_percent(self._connections(), args, flags)
        return skin_edits.skin_percent(self._connections(), args, flags)

    def parentConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the targets and weight names of a constraint."""
        return self._constraint("parentConstraint", args, flags)

    def pointConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the targets and weight names of a constraint."""
        return self._constraint("pointConstraint", args, flags)

    def orientConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the targets and weight names of a constraint."""
        return self._constraint("orientConstraint", args, flags)

    def aimConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the targets and weight names of a constraint."""
        return self._constraint("aimConstraint", args, flags)

    def normalConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Turn the last node to the normals of meshes where they are nearest
        it. With `query`, the targets and weight names of a constraint."""
        return self._constraint("normalConstraint", args, flags)

    def tangentConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Turn the last node to the tangents of curves where they are
        nearest it. With `query`, the targets and weight names."""
        return self._constraint("tangentConstraint", args, flags)

    def pointOnPolyConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Put the last node on meshes, at the UVs of the vertex, the edge or
        the face that names each. With `query`, the targets and weight names."""
        return self._constraint("pointOnPolyConstraint", args, flags)

    def scaleConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the targets and weight names of a constraint."""
        return self._constraint("scaleConstraint", args, flags)

    def _constraint(
        self, command: str, args: tuple[Any, ...], flags: dict[str, Any]
    ) -> Any:
        args, flags = self._read(command, args, flags)
        if flags.get("query"):
            return constraints.constraint(
                command, self._connections(), self._or_selected(args), flags
            )
        names = self._node_names()
        chosen = []
        if command == "pointOnPolyConstraint":
            chosen = self._selection.texts(names)
        args = nodes.spread(names, args)
        return constraint_edits.constrain(
            names, self._connections, command, args, flags, chosen
        )

    def cluster(self, *args: Any, **flags: Any) -> list[str] | None:
        """A cluster of meshes or of some of their vertices, of none with
        `ignoreSelected`, its handle selected. With `edit`, more meshes for it
        with `geometry`, and with `query` the shapes it deforms."""
        args, flags = self._read("cluster", args, flags)
        if flags.get("query"):
            return self._deformer_query("cluster", args, flags)
        if flags.get("edit"):
            names = self._node_names()
            args = self._or_selected(args)
            handle = deformer_edits.cluster_edit(names, self._connections, args, flags)
            if handle is not None:
                self._selection.take(handle)
            return None
        names = self._node_names()
        selected = tuple(self._selection.texts(names))
        handle, made = deformer_edits.cluster(
            names, self._connections, nodes.spread(names, args), selected, flags
        )
        self._selection.take(handle)
        return made

    def _deformer_query(
        self, command: str, args: tuple[Any, ...], flags: dict[str, Any]
    ) -> Any:
        args = self._or_selected(args)
        return deformer_edits.deformer_query(self._connections(), command, args, flags)

    def lattice(self, *args: Any, **flags: Any) -> list[str]:
        """A lattice and its base on a mesh with no history, on what is
        selected unless `ignoreSelected`, or on nothing, the lattice selected.
        With `query`, the shapes one deforms with `geometry`."""
        args, flags = self._read("lattice", args, flags)
        if flags.get("query"):
            return self._deformer_query("lattice", args, flags)
        if not flags.get("ignoreSelected"):
            args = self._or_selected(args)
        frame, made = deformer_edits.lattice(
            self._node_names(), self._connections, args, flags
        )
        self._selection.take(frame)
        return made

    def polyPlane(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A plane mesh, made by a `polyPlane` node unless
        `constructionHistory` is off, its transform selected."""
        return self._primitive("polyPlane", shape_edits.poly_plane, args, flags)

    def polyCube(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A cube mesh of one subdivision, made by a `polyCube` node unless
        `constructionHistory` is off, its transform selected."""
        return self._primitive("polyCube", shape_edits.poly_cube, args, flags)

    def polySphere(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A sphere mesh, made by a `polySphere` node unless
        `constructionHistory` is off, its transform selected."""
        return self._primitive("polySphere", shape_edits.poly_sphere, args, flags)

    def polyCylinder(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A cylinder mesh, made by a `polyCylinder` node unless
        `constructionHistory` is off."""
        return self._primitive("polyCylinder", shape_edits.poly_cylinder, args, flags)

    def polyCone(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A cone mesh, made by a `polyCone` node unless
        `constructionHistory` is off."""
        return self._primitive("polyCone", shape_edits.poly_cone, args, flags)

    def nurbsPlane(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A flat surface, made by a `makeNurbPlane` node unless
        `constructionHistory` is off."""
        return self._primitive("nurbsPlane", shape_edits.nurbs_plane, args, flags)

    def cylinder(self, *args: Any, **flags: Any) -> list[str]:
        """A tube of a surface, made by a `makeNurbCylinder` node unless
        `constructionHistory` is off."""
        return self._primitive("cylinder", shape_edits.cylinder, args, flags)

    def circle(self, *args: Any, **flags: Any) -> list[str]:
        """A circle curve, made by a `makeNurbCircle` node unless
        `constructionHistory` is off, its transform selected."""
        return self._primitive("circle", shape_edits.make_circle, args, flags)

    def _primitive(
        self,
        command: str,
        make: Callable[
            [Names, Callable[[], connections.Wiring], dict[str, Any]],
            tuple[Node, list[str]],
        ],
        args: tuple[Any, ...],
        flags: dict[str, Any],
    ) -> list[str]:
        args, flags = self._read(command, args, flags)
        if args:
            raise NotImplementedError(f"{command} of the objects given")
        holder, made = make(self._node_names(), self._connections, flags)
        self._selection.take(holder)
        return made

    def polyColorPerVertex(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Colour the vertices of a mesh with no history or `remove` their
        colour, or with `query` the colours of vertices."""
        args, flags = self._read_selected("polyColorPerVertex", args, flags)
        return mesh_edits.color_per_vertex(self._connections(), args, flags)

    def reorderDeformers(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Put a deformer right after another in the chain of a mesh."""
        flags = self._flags("reorderDeformers", flags)
        names = self._node_names()
        texts = self._selection.texts(names)
        deformer_edits.reorder_deformers(names, self._connections, args, texts, flags)

    def deltaMush(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A delta mush on a mesh with no history."""
        args, flags = self._read_selected("deltaMush", args, flags)
        names = self._node_names()
        made = deformer_edits.delta_mush(names, self._connections, args, flags)
        # Maya selects the deformer
        self._selection.take(self._node_names().one(made[0])[0])
        return made

    def softMod(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """A soft modification of shapes or of some of their points, its
        handle selected, or with `query` the shapes one deforms."""
        args, flags = self._read("softMod", args, flags)
        if flags.get("query"):
            return self._deformer_query("softMod", args, flags)
        handle, made = handle_deformers.soft_mod(
            self._node_names(), self._connections, self._or_selected(args), flags
        )
        self._selection.take(handle)
        return made

    def gravity(self, *args: Any, **flags: Any) -> list[str]:
        """A gravity field, selected, at a `position` or under an object."""
        args, flags = self._read("gravity", args, flags)
        names = self._node_names()
        objects = args or tuple(self._selection.texts(names, in_dag=True))
        node, made = fields.gravity(names, self._connections, objects, flags)
        self._selection.take(node)
        return made

    def imagePlane(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A plane that shows an image, selected, under a `camera` or on its
        own."""
        args, flags = self._read("imagePlane", args, flags)
        names = self._node_names()
        made = image_planes.image_plane(names, self._connections, args, flags)
        self._selection.take(made[0])
        return [node.name for node in made]

    def cacheFile(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Make the node that plays the files of a geometry cache, with
        `createCacheNode` or `attachFile`, or query one. Writes no cache."""
        args, flags = self._read_selected("cacheFile", args, flags)
        names = self._node_names()
        return cache_files.cache_file(names, self._connections, args, flags)

    def cacheFileCombine(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Make the blend that combines the caches of objects, connect one
        more to it with `connectCache`, or with `query` name it."""
        args, flags = self._read_selected("cacheFileCombine", args, flags)
        names = self._node_names()
        return cache_files.cache_file_combine(
            names, self._connections, args, flags, self._selection.take
        )

    def nonLinear(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """A bend, flare, sine, squash, twist or wave of shapes, its handle
        selected. With `edit` and `query`, the values of its attributes, and
        with `query` the shapes it deforms too."""
        # Its types have flags of their own, the attributes they add
        settings = handle_deformers.SETTINGS
        own = {flag: value for flag, value in flags.items() if flag in settings}
        flags = {flag: v for flag, v in flags.items() if flag not in settings}
        args, flags = self._read("nonLinear", args, flags)
        given = {}
        for flag, value in own.items():
            if not flags.get("query"):
                kind = handle_deformers.SETTING_KINDS[settings[flag]]
                value = flag_value(self._scene.units, flag, kind, value)
            given[settings[flag]] = value
        args = self._or_selected(args)
        if flags.get("query"):
            if given:
                return handle_deformers.non_linear_query(
                    self._connections(), args, given
                )
            return self._deformer_query("nonLinear", args, flags)
        if flags.get("edit"):
            handle_deformers.non_linear_edit(self._connections(), args, flags, given)
            return None
        handle, made = handle_deformers.non_linear(
            self._node_names(), self._connections, args, flags, given
        )
        self._selection.take(handle)
        return made

    def tension(self, *args: Any, **flags: Any) -> Any:
        """A tension deformer on shapes, selected, or with `query` the
        shapes one deforms."""
        args, flags = self._read("tension", args, flags)
        if flags.get("query"):
            return self._deformer_query("tension", args, flags)
        names = self._node_names()
        made = handle_deformers.tension(
            names, self._connections, self._or_selected(args), flags
        )
        self._selection.take(self._node_names().one(made[0])[0])
        return made

    def wire(self, *args: Any, **flags: Any) -> Any:
        """A wire deformer of shapes along curves, which it selects. With
        `edit`, its values and more curves, with `query` its curves, their
        number, its values or the shapes it deforms."""
        args, flags = self._read("wire", args, flags)
        args = self._or_selected(args)
        if flags.get("query"):
            if flags.get("geometry") or flags.get("geometryIndices"):
                return self._deformer_query("wire", args, flags)
            return handle_deformers.wire_query(self._connections(), args, flags)
        names = self._node_names()
        if flags.get("edit"):
            handle_deformers.wire_edit(names, self._connections, args, flags)
            return None
        made, curves = handle_deformers.wire(names, self._connections, args, flags)
        names = self._node_names()
        self._selection.take(*(names.one(word)[0] for word in curves))
        return made

    def deformer(self, *args: Any, **flags: Any) -> Any:
        """A deformer of a `type` on a mesh with no history, a delta mush, or
        with `query` the shapes a deformer gives their geometry. With `edit`,
        meshes given to a deformer or taken from it with `remove`."""
        args, flags = self._read("deformer", args, flags)
        if flags.get("query"):
            return self._deformer_query("deformer", args, flags)
        args = self._or_selected(args)
        if flags.get("edit"):
            deformer_edits.deformer_edit(
                self._node_names(), self._connections, args, flags
            )
            return None
        names = self._node_names()
        return deformer_edits.deformer(names, self._connections, args, flags)

    def percent(self, *args: Any, **flags: Any) -> list[float] | None:
        """Set the weight a cluster or a delta mush gives vertices to
        `value`, or query them."""
        flags = self._flags("percent", flags)
        if len(args) == 1:
            args += tuple(self._selection.texts(self._node_names()))
        return deformer_edits.percent(
            self._node_names(), self._connections(), args, flags
        )

    def copySkinWeights(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Copy weights between the skin clusters of meshes whose points are
        in the same places."""
        args, flags = self._read_selected("copySkinWeights", args, flags)
        skin_edits.copy_skin_weights(self._connections(), args, flags)

    def deformerWeights(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Write the weights of a skin cluster to an XML file with `export`,
        or take them from one with `import`, and return its path."""
        flags = self._flags("deformerWeights", flags)
        return weight_files.deformer_weights(self._connections(), args, flags)

    def copyDeformerWeights(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Refused, but without shapes, which raises as Maya does."""
        args, flags = self._read_selected("copyDeformerWeights", args, flags)
        weight_files.copy_deformer_weights(args, flags)

    def bakePartialHistory(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Delete the history of shapes but for their deformers."""
        args, flags = self._read_selected("bakePartialHistory", args, flags)
        names = self._node_names()
        return deformer_edits.bake_partial_history(
            names, self._connections, args, flags
        )

    def poleVectorConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Make a pole vector constraint of an IK handle to targets, or with
        `query` its targets and weight names."""
        return self._constraint("poleVectorConstraint", args, flags)

    def ikHandle(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the joints, effector and solver of an IK handle, or
        with `edit` turn handles on or off."""
        args, flags = self._read("ikHandle", args, flags)
        if not flags.get("query") and not flags.get("edit"):
            # Maya passes over the names given
            handle, made = ik_edits.ik_handle(
                self._node_names(), self._connections, self._selection, flags
            )
            self._selection.take(handle)
            return made
        args = self._or_selected(args)
        if flags.get("edit"):
            ik_edits.edit_handle(self._node_names(), self._connections(), args, flags)
            return None
        return rig.ik_handle(self._connections(), args, flags)

    def joint(self, *args: Any, **flags: Any) -> Any:
        """A joint under the selected joint at `position`, selected, or with
        `query` where a joint is, its orientation and radius, or with `edit`
        its radius."""
        args, flags = self._read("joint", args, flags)
        if flags.get("query"):
            return rig.joint(self._connections(), self._or_selected(args), flags)
        if flags.get("edit"):
            return rig.edit_joint(self._connections(), self._or_selected(args), flags)
        names = self._node_names()
        words = rig.joint_words(strings(args))
        selected = [names.one(word)[0] for word in words]
        if not args:
            selected = [e.node for e in self._selection.entries() if not e.rest]
        node = rig.make_joint(names, self._connections, selected, flags)
        self._selection.take(node)
        return names.name(node)

    def camera(self, *args: Any, **flags: Any) -> Any:
        """With `query`, the lens, film back and clipping of a camera."""
        args, flags = self._read("camera", args, flags)
        if not args and not flags.get("query") and not flags.get("edit"):
            names = self._node_names()
            made = rig.make_camera(names, self._connections, flags)
            # Maya selects the transform of the new camera
            self._selection.take(names.one(made[0])[0])
            return made
        # Maya does not take the camera selected
        args = nodes.spread(self._node_names(), args)
        return rig.camera(self._connections(), args, flags)

    def blendShape(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the targets, weights and envelope of a blend shape."""
        args, flags = self._read_selected("blendShape", args, flags)
        if flags.get("query"):
            return rig.blend_shape(self._connections(), args, flags)
        names = self._node_names()
        if not flags.get("edit"):
            args = nodes.spread(names, args)
        return deformer_edits.blend_shape(names, self._connections, args, flags)

    def transformLimits(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the limits of a transform and whether they are on."""
        args, flags = self._read("transformLimits", args, flags)
        return rig.transform_limits(self._connections(), self._or_selected(args), flags)

    def listHistory(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The nodes upstream of nodes, or downstream with `future`, the node
        first. A transform stands for its shape unless `leaf` is off."""
        args, flags = self._read_selected("listHistory", args, flags)
        return history.list_history(self._connections(), args, flags)

    def curve(self, *args: Any, **flags: Any) -> str:
        """A NURBS curve through `point`, of `degree`, under a transform named
        `name` or `curve1`, and select it."""
        args, flags = self._read("curve", args, flags)
        names = self._node_names()
        node = shape_edits.curve(names, self._connections, args, flags)
        self._selection.take(node)
        return names.name(node)

    def reverseCurve(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Turn a curve with no history end for end."""
        args, flags = self._read("reverseCurve", args, flags)
        selected = self._selection.texts(self._node_names())
        found = curve_edits.reverse_curve(self._connections(), args, selected, flags)
        self.select(clear=True)
        return found

    def closeCurve(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Close a curve with no history, its first points repeated, or open
        one that is closed. A curve of a degree above 1 needs `preserveShape`
        off."""
        args, flags = self._read("closeCurve", args, flags)
        selected = self._selection.texts(self._node_names())
        found = curve_edits.close_curve(self._connections(), args, selected, flags)
        self.select(clear=True)
        return found

    def reverseSurface(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Turn a surface with no history around, or put u in place of v,
        after `direction`."""
        args, flags = self._read("reverseSurface", args, flags)
        selected = self._selection.texts(self._node_names())
        return curve_edits.reverse_surface(self._connections(), args, selected, flags)

    def attachCurve(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Join curves with no history at their closest ends, in the first one
        or in a new curve with `replaceOriginal` off."""
        return self._change_curve("attachCurve", nurbs_edits.attach_curve, args, flags)

    def rebuildCurve(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Give a curve with no history even spans, or another degree on its
        points with `keepControlPoints`, in place or in a new curve with
        `replaceOriginal` off."""
        return self._change_curve(
            "rebuildCurve", nurbs_edits.rebuild_curve, args, flags
        )

    def rebuildSurface(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Give a surface with no history even spans along `direction`, or
        other degrees on its points with `keepControlPoints`, in place or in a
        new surface with `replaceOriginal` off."""
        return self._change_curve(
            "rebuildSurface", nurbs_edits.rebuild_surface, args, flags
        )

    def fitBspline(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Make a cubic curve with no history through the control points of a
        curve."""
        return self._make("fitBspline", nurbs_edits.fit_bspline, args, flags)

    def loft(self, *args: Any, **flags: Any) -> list[str]:
        """Make a surface with no history through curves."""
        return self._make("loft", nurbs_edits.loft, args, flags)

    def duplicateCurve(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Make a curve with no history along an isoparm of a surface, or from
        a curve."""
        return self._make("duplicateCurve", nurbs_edits.duplicate_curve, args, flags)

    def polyToCurve(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Make a curve of `degree` 1 or 3 with no history through the
        vertices of mesh edges in a row."""
        args, flags = self._read("polyToCurve", args, flags)
        words = self._or_selected(args)
        wiring = self._connections()
        made = [nurbs_edits.poly_to_curve(wiring, words, flags, not args)]
        self.select(made)
        return made

    def pointOnSurface(self, *args: Any, **flags: Any) -> list[float]:  # noqa: N802
        """Where a surface is in the world at `parameterU` and `parameterV`, or
        its normal or a tangent there."""
        args, flags = self._read_selected("pointOnSurface", args, flags)
        return nurbs_edits.point_on_surface(self._connections(), args, flags)

    def arclen(self, *args: Any, **flags: Any) -> float:
        """The length of a curve in the world."""
        args, flags = self._read("arclen", args, flags)
        selected = self._selection.texts(self._node_names())
        return curve_edits.arclen(self._connections(), args, selected, flags)

    def makeIdentity(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Reset the placing values of transforms, or with `apply` freeze
        them into the curves and surfaces under them."""
        args, flags = self._read("makeIdentity", args, flags)
        geometry_edits.make_identity(
            self._connections(), self._or_selected(args), flags
        )

    def reorder(self, *args: Any, **flags: Any) -> None:
        """Move DAG nodes among their siblings, to the `front`, the `back`,
        or by `relative` places."""
        args, flags = self._read("reorder", args, flags)
        display.reorder(
            self._node_names(), self._connections, self._or_selected(args), flags
        )

    def duplicate(self, *args: Any, **flags: Any) -> list[str]:
        """Copy nodes with what is under them, their values and their set
        memberships, under the same parent, named `name` or after them. A
        shape copies its transform. Returns the copies, shapes left out."""
        flags = self._flags("duplicate", flags)
        args = self._or_selected(args)
        wiring = self._connections()
        found, copies = duplicate.duplicate(self._scene, wiring, args, flags)
        self._selection.follow(copies)
        return found

    def expression(self, *args: Any, **flags: Any) -> Any:
        """Make an expression node from `string`, named `name`, its bare
        attribute names those of `object`, with the conversions of
        `unitConversion`. With `query`, its `string` with the plugs it is
        connected to, or its `object`."""
        args, flags = self._read("expression", args, flags)
        return expressions.expression(self._scene, self._connections(), args, flags)

    def instance(self, *args: Any, **flags: Any) -> list[str]:
        """New transforms named `name` or after the nodes, under the same
        parents, holding the children of the nodes as instances. A shape
        instances its transform. Made from the selection, they are selected."""
        args, flags = self._read("instance", args, flags)
        given = self._or_selected(args)
        wiring = self._connections()
        made, copies = duplicate.instance(self._scene, wiring, given, flags)
        self._selection.follow(copies)
        return [node.name for node in made]

    def namespace(self, *args: Any, **flags: Any) -> Any:
        """Add (`addNamespace` under `parent`), set (`setNamespace`), rename,
        move (`moveNamespace`) and remove namespaces, or tell whether one
        `exists`. Nodes made or renamed after `setNamespace` go in it."""
        flags = self._flags("namespace", flags)
        names = self._node_names()

        def delete(words: tuple[str, ...]) -> None:
            node_removal.delete(self._scene, self._connections(), words, {})

        return spaces.namespace(self._scene, names, delete, args, flags)

    def namespaceInfo(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Every namespace of the scene, with `listOnlyNamespaces` and
        `recurse`, or with `currentNamespace` the root one."""
        flags = self._flags("namespaceInfo", flags)
        return scenes.namespace_info(self._node_names(), args, flags)

    def unknownPlugin(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """The plugins Maya did not find. Those the file requires count as
        loaded, so there are none to `list` or to `remove`."""
        flags = self._flags("unknownPlugin", flags)
        session.unknown_plugin(self._plugins, args, flags)

    def unknownNode(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Maya's error for a node of a known type, which every node is."""
        args, flags = self._read_selected("unknownNode", args, flags)
        session.unknown_node(self._node_names(), args, flags)

    def allNodeTypes(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """The node types known, those of Maya and those of plugins that
        `add_node_types` added."""
        check_flags("allNodeTypes", self._flags("allNodeTypes", flags), ())
        return sorted(TYPE_IDS)

    def dgeval(self, *args: Any, **flags: Any) -> int:
        """Nothing to compute ahead."""
        args, flags = self._read_selected("dgeval", args, flags)
        check_flags("dgeval", flags, ("verbose",))
        for word in strings(args):
            self._node_names().one(word.partition(".")[0])
        return 0

    def makePaintable(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Nothing to paint."""
        self._flags("makePaintable", flags)

    def jointDisplayScale(self, *args: Any, **flags: Any) -> float | None:  # noqa: N802
        """The size joints are drawn at, 1 at first, which no file keeps."""
        flags = self._flags("jointDisplayScale", flags)
        return self._interface.joint_display_scale(args, flags)

    def colorManagementFileRules(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The colour space the rules Maya starts with give the file to
        `evaluate`."""
        return session.file_rules(args, self._flags("colorManagementFileRules", flags))

    def scriptNode(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Make a script node from `beforeScript`, `afterScript`,
        `scriptType` and `sourceType`, or with `edit` and `query` change or
        tell what one holds. Scripts are never run."""
        flags = self._flags("scriptNode", flags)
        names = self._node_names()
        return script_nodes.script_node(names, self._connections, args, flags)

    def shot(self, *args: Any, **flags: Any) -> Any:
        """Make a shot of the camera sequencer, over the playback range with
        no `startTime` and no `endTime`, or with `edit` and `query` change
        or tell its times, `track`, `shotName`, `currentCamera` and sound."""
        flags = self._flags("shot", flags)

        def playback() -> tuple[float, float]:
            return (
                self.playbackOptions(query=True, minTime=True),
                self.playbackOptions(query=True, maxTime=True),
            )

        names = self._node_names()
        return shots.shot(names, self._connections, args, flags, playback)

    def sculptTarget(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Set the `target` of a blend shape that moved points go to, or
        with `regenerate` make the mesh of one that has none again."""
        args, flags = self._read_selected("sculptTarget", args, flags)
        names = self._node_names()
        return blend_targets.sculpt_target(names, self._connections, args, flags)

    def uvLink(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Link a `texture` to a `uvSet` of a mesh, or with `query` the sets
        it takes from the meshes it shades."""
        flags = self._flags("uvLink", flags)
        return uv_links.uv_link(self._connections(), args, flags)

    def createRenderLayer(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """A legacy render layer of the nodes and what is under them, unless
        `noRecurse` or `empty`."""
        args, flags = self._read_selected("createRenderLayer", args, flags)
        names = self._node_names()
        layer = render_layers.create_render_layer(names, self._connections, args, flags)
        return self._node_names().name(layer)

    def dagPose(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Save where nodes stand in a pose with `save`, or with `query` the
        `bindPose` of a node or the `members` of a pose."""
        args, flags = self._read_selected("dagPose", args, flags)
        return poses.dag_pose(self._node_names(), self._connections, args, flags)

    def toggle(self, *args: Any, **flags: Any) -> bool | None:
        """Turn `controlVertex`, `editPoint`, `hull`, `localAxis` and
        `template` on or off, to `state` when given, or tell one with
        `query`."""
        flags = self._flags("toggle", flags)
        names = self._node_names()
        words = strings(args) or self._selection.texts(names)
        return display.toggle(self._connections(), tuple(words), flags)

    def polyOptions(self, *args: Any, **flags: Any) -> list[Any] | None:  # noqa: N802
        """Set how meshes show their colours with `colorShadedDisplay`,
        `colorMaterialChannel` and `materialBlend`, or tell it with
        `query`."""
        args, flags = self._read_selected("polyOptions", args, flags)
        return display.poly_options(self._connections(), args, flags)

    def mute(self, *args: Any, **flags: Any) -> bool | None:
        """With `query`, whether the animation of a plug is muted."""
        args, flags = self._read_selected("mute", args, flags)
        return channels.mute(self._connections(), args, flags)

    def listAnimatable(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The keyable, unlocked plugs of nodes and of their shapes, by
        attribute name, or with `type` the types that have some."""
        args, flags = self._read_selected("listAnimatable", args, flags)
        return channels.list_animatable(self._connections(), args, flags)

    def snapKey(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Move keys to the nearest multiple of `timeMultiple`, 1 by
        default, or their values to one of `valueMultiple`. Returns how many
        keys were in the way of others."""
        args, flags = self._read("snapKey", args, flags)
        args, flags = self._keys_asked("snapKey: ", args, flags)
        if not args:
            raise TypeError("Error retrieving default arguments")
        return key_edits.snap_key(self._connections(), args, flags)

    def CenterPivot(self, *args: Any) -> None:  # noqa: N802
        """`xform` with `centerPivots`, Maya's menu item."""
        self.xform(*args, centerPivots=True)

    def DeleteHistory(self, *args: Any) -> None:  # noqa: N802
        """`delete` with `constructionHistory`, Maya's menu item."""
        self.delete(*args, constructionHistory=True)

    def CreateCluster(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """`cluster` of what is given or selected, Maya's menu item, which
        takes no name. Selects the cluster too."""
        try:
            made = self.cluster(*args, envelope=1)
        except RuntimeError as problem:
            if str(problem) != NOTHING:
                raise
            return
        assert made is not None  # nothing is asked
        self.select(made[::-1])
