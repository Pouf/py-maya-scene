"""`maya.cmds` commands on a scene file, `Scene.cmds`."""

from __future__ import annotations

from itertools import chain
from typing import TYPE_CHECKING, Any

from . import (
    attributes,
    boxes,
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
    file_paths,
    geometry_edits,
    history,
    ik_edits,
    key_copies,
    key_edits,
    layer_edits,
    mesh_edits,
    mesh_queries,
    mesh_walks,
    node_edits,
    node_removal,
    nodes,
    nurbs_edits,
    placing,
    point_edits,
    polygon_edits,
    reference_files,
    references,
    rig,
    scenes,
    selection,
    session,
    set_edits,
    shape_edits,
    skin_edits,
    sounds,
    spaces,
)
from .flags import check_flags, long_flags, strings
from .names import Names

if TYPE_CHECKING:
    from typing import Callable

    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.reference_values import Driven
    from ..models.scene import Scene
    from .names import Named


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
            self._wiring = connections.Wiring(self._node_names(), self._wiring)
            self._wiring.selected_keys = self._selection.keys
            self._resets = self._scene._resets
        return self._wiring

    def _driven(self, attribute: Attribute) -> Driven:
        return attributes.driven(self._connections(), attribute)

    def _or_selected(self, args: tuple[Any, ...]) -> tuple[Any, ...]:
        """The arguments, or what is selected when there are none."""
        names = self._node_names()
        if args:
            return nodes.spread(names, args)
        return tuple(self._selection.texts(names))

    def _or_selected_keys(self, args: tuple[Any, ...]) -> tuple[Any, ...]:
        """The arguments of a key command, or what is selected when there
        are none. The command reads the patterns itself, a curve that a
        pattern finds with the node it drives counts once."""
        return args or tuple(self._selection.texts(self._node_names()))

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
            return self._or_selected_keys(args), flags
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
        flags = long_flags("select", flags)
        names = self._node_names()
        selection.select(names, self._connections, self._selection, args, flags)

    def ls(self, *args: Any, **flags: Any) -> list[str]:
        """The nodes of the scene, or those the names, patterns and flags
        pick, or what is selected with `selection`. `materials` and
        `textures` are the nodes of Maya's default shader and texture lists."""
        flags = long_flags("ls", flags)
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
        flags = long_flags("nodeType", flags)
        if not args:
            return None
        return nodes.node_type(self._node_names(), args, flags)

    def objectType(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The type of a node, or with `isType` and `isAType` whether it is
        of a type, or of a type or one it inherits."""
        flags = long_flags("objectType", flags)
        return nodes.object_type(self._node_names(), args, flags)

    def setAttr(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Set the value of a plug, given in the scene's units, and with
        `lock`, `keyable` and `channelBox` its flags. Maya's `RuntimeError`
        for a plug that is locked or connected and for a number past its
        limits, unless `clamp` is asked. Text needs `type="string"`."""
        point_edits.set_attr(self._connections(), args, long_flags("setAttr", flags))

    def connectAttr(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Connect a plug to another and return what Maya prints. Maya's
        `RuntimeError` for a destination that is locked or connected, unless
        `force` is asked, and for kinds of value that do not go together.
        `nextAvailable` takes the next free element of a multi. A connection
        Maya would put a conversion node on gets one, as in Maya."""
        flags = long_flags("connectAttr", flags)
        return edits.connect_attr(self._scene, self._connections(), args, flags)

    def disconnectAttr(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Remove the connection from a plug to another and return what Maya
        prints. The destination keeps the value its source gave, and raises
        `NotImplementedError` when that value is one Maya computes. A
        conversion node the connection went through is deleted."""
        flags = long_flags("disconnectAttr", flags)
        return node_removal.disconnect(self._scene, self._connections(), args, flags)

    def addAttr(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Add an attribute to nodes, with the flags of Maya's command. A
        compound is made once its children are all added, as in Maya.
        Numbers given for a default or a limit are in centimetres, radians
        and seconds, as Maya takes them. With `query` or `edit`, what the
        file's `addAttr` holds of a plug, or its limits, default, nice name
        and enum names changed."""
        flags = long_flags("addAttr", flags)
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
        edits.add_attr(self._scene, names, self._compounds, args, flags)
        return None

    def deleteAttr(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Remove an attribute the file added to a node, with its children,
        its values and its connections."""
        flags = long_flags("deleteAttr", flags)
        edits.delete_attr(self._scene, self._connections(), args, flags)

    def createNode(self, *args: Any, **flags: Any) -> str | None:  # noqa: N802
        """Add a node of a type, named and parented as `createNode` does. A
        shape made with no parent gets a transform of its own. The node
        starts with the values Maya gives a new node of its type."""
        flags = long_flags("createNode", flags)
        names = self._node_names()
        node = node_edits.create_node(
            self._scene, names, self._connections, args, flags
        )
        if node is None:
            return None
        if not flags.get("skipSelect"):
            self._selection.take(node)
        return self._node_names().name(node)

    def shadingNode(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Add a node as `createNode` does, put in Maya's list of shaders,
        textures or utilities with `asShader`, `asTexture` or `asUtility`,
        or a light in the default light set with `asLight`, and select it."""
        flags = long_flags("shadingNode", flags)
        node, selected = set_edits.shading_node(self._connections(), args, flags)
        self._selection.take(selected)
        return self._node_names().name(node)

    def delete(self, *args: Any, **flags: Any) -> None:
        """Remove nodes, with what is under them, their connections and the
        nodes Maya deletes along, such as the animation curves of a deleted
        node. The plugs they drove keep the values they gave. Also removes
        faces of meshes with no history."""
        flags = long_flags("delete", flags)
        args = self._or_selected(args)
        if not flags:
            faces, args = polygon_edits.faces_named(self._node_names(), args)
            if faces:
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
        flags = long_flags("parent", flags)
        if flags.get("removeObject"):
            args = self._or_selected(args)
            node_edits.parent(self._scene, names, args, flags, self._connections)
            return None
        # Maya counts a name given twice once
        given = strings(args)
        words = list(dict.fromkeys(given))
        args = tuple(words)
        if not words:
            args = self._or_selected(())
        elif len(words) == 1 and not flags.get("world"):
            last = self._selection.text(names, -1)
            if last is not None:
                # Components and plugs are no parent
                part = "." in last
                if part or names.one(last)[0] is names.one(words[0])[0]:
                    if len(given) > 1:
                        # The node given twice, measured in Maya
                        raise RuntimeError("Not enough objects or values.")
                    raise NotImplementedError(f"parent of {words[0]} under {last}")
                # One node goes under the node selected last
                args = (words[0], last)
        if flags.get("addObject"):
            added = duplicate.add_parent(self._scene, self._connections(), args, flags)
            # Maya selects the new instances and names them by their new paths
            self._selection.take_paths(*added)
            return [names.name(node, path) for node, path in added]
        flags.pop("addObject", None)
        moved = node_edits.parent(self._scene, names, args, flags, self._connections)
        if moved is None:
            return None
        # Maya selects the nodes it moved
        self._selection.take(*moved)
        return [names.name(node) for node in moved]

    def group(self, *args: Any, **flags: Any) -> str:
        """Group the nodes, or what is selected, under a transform named
        `name` or `group1`, with its pivots at the center of their box, and
        select it. With `empty`, a transform named `null1`."""
        flags = long_flags("group", flags)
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
        flags = long_flags("spaceLocator", flags)
        names = self._node_names()
        node = display.space_locator(names, self._connections, args, flags)
        self._selection.take(node)
        return [names.name(node)]

    def hide(self, *args: Any, **flags: Any) -> None:
        """Hide nodes, or with `all` every node under the world. What is
        hidden is no longer selected."""
        flags = long_flags("hide", flags)
        hidden = display.hide(
            self._node_names(), self._connections(), self._or_selected(args), flags
        )
        if flags.get("allObjects"):
            self._selection.take()
        else:
            self._selection.drop(hidden)

    def showHidden(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Show nodes, with `above` their parents too, or with `all` every
        DAG node."""
        flags = long_flags("showHidden", flags)
        args = self._or_selected(args)
        display.show_hidden(self._node_names(), self._connections(), args, flags)

    def createDisplayLayer(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """A display layer of the nodes given or selected and what is under
        them, of none with `empty`, of the nodes alone with `noRecurse`."""
        flags = long_flags("createDisplayLayer", flags)
        names = self._node_names()
        if not flags.get("empty"):
            args = self._or_selected(args)
        layer = display.create_display_layer(names, self._connections, args, flags)
        return names.name(layer)

    def editDisplayLayerMembers(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Put nodes and what is under them in a layer and give how many
        moved, the default layer taking them out of theirs. With `query`,
        the members of a layer."""
        flags = long_flags("editDisplayLayerMembers", flags)
        names = self._node_names()
        args = nodes.spread(names, args)
        return display.edit_display_layer_members(
            names, self._connections(), args, flags
        )

    def pointPosition(self, *args: Any, **flags: Any) -> list[float]:  # noqa: N802
        """Where a point of a shape is, in the world or with `local` in the
        shape's own space, from the points and tweaks the file stores."""
        flags = long_flags("pointPosition", flags)
        return components.point_position(self._connections(), args, flags)

    def exactWorldBoundingBox(self, *args: Any, **flags: Any) -> list[float]:  # noqa: N802
        """The world box of the points of the shapes at or under the nodes."""
        flags = long_flags("exactWorldBoundingBox", flags)
        args = self._or_selected(args)
        return boxes.exact_world_bounding_box(self._connections(), args, flags)

    def polyEvaluate(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The counts, boxes, shells and areas of a mesh, from its topology,
        which deformers keep from the original shape."""
        flags = long_flags("polyEvaluate", flags)
        names = self._node_names()
        selected = self._selection.texts(names)
        args = nodes.spread(names, args)
        return mesh_queries.poly_evaluate(self._connections(), selected, args, flags)

    def polyInfo(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The vertices of the faces or the edges of a mesh, as text."""
        flags = long_flags("polyInfo", flags)
        args = self._or_selected(args)
        return mesh_queries.poly_info(self._connections(), args, flags)

    def filterExpand(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The objects and components given or selected of the kinds the
        `selectionMask` names, components one by one unless `expand` is off."""
        flags = long_flags("filterExpand", flags)
        args = self._or_selected(args)
        return components.filter_expand(self._connections(), args, flags)

    def polyListComponentConversion(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Mesh components turned into vertices, edges, faces or UVs."""
        flags = long_flags("polyListComponentConversion", flags)
        args = self._or_selected(args)
        return mesh_queries.component_conversion(self._connections(), args, flags)

    def polyColorSet(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the colour sets of a mesh and the current one."""
        flags = long_flags("polyColorSet", flags)
        args = self._or_selected(args)
        if not flags.get("query"):
            return mesh_edits.color_set_edit(self._connections(), args, flags)
        return mesh_queries.color_set(self._connections(), args, flags)

    def polyUVSet(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the UV sets of a mesh and the current one."""
        flags = long_flags("polyUVSet", flags)
        args = self._or_selected(args)
        if not flags.get("query"):
            return mesh_edits.uv_set_edit(self._connections(), args, flags)
        return mesh_queries.uv_set(self._connections(), args, flags)

    def polyEditUV(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Move, turn and scale the UVs of a mesh with no history, or with
        `query` where they are."""
        flags = long_flags("polyEditUV", flags)
        args = self._or_selected(args)
        return mesh_edits.edit_uv(self._connections(), args, flags)

    def polyMoveVertex(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Push the vertices of a mesh with no history along their normals by
        `localTranslateZ`, its tweaks put into its points. Needs
        `constructionHistory` off."""
        flags = long_flags("polyMoveVertex", flags)
        args = self._or_selected(args)
        shape, moved = mesh_edits.move_vertex(self._connections(), args, flags)
        self._selection.drop_parts(shape)
        self.select(moved, add=True)

    def _edit_mesh(
        self,
        command: str,
        edit: Callable[..., polygon_edits.Left],
        args: tuple[Any, ...],
        flags: dict[str, Any],
    ) -> None:
        """Run a polygon command, and select what it leaves of the mesh in
        place of its other components."""
        flags = long_flags(command, flags)
        args = self._or_selected(args)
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
        flags = long_flags(command, flags)
        args = self._or_selected(args)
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
        flags = long_flags(command, flags)
        args = self._or_selected(args)
        found, changed = change(self._connections(), args, flags)
        self.select(found, clear=changed)
        return found

    def polySelect(self, *args: Any, **flags: Any) -> list[Any] | None:  # noqa: N802
        """Select edges of the first mesh given by `edgeLoop`, `edgeRing`,
        `edgeBorder`, `edgeLoopOrBorder`, a path between two of them or
        `shortestEdgePath` between two vertices, and faces by
        `extendToShell`. Returns their numbers, or their names with
        `asSelectString`."""
        flags = long_flags("polySelect", flags)
        args = self._or_selected(args)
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
        flags = long_flags("polySelectSp", flags)
        args = self._or_selected(args)
        found = mesh_walks.walk_components(self._connections(), args, flags)
        if not flags.get("query"):
            self.select(found, clear=not found)
        return found or None

    def polySelectConstraint(self, **flags: Any) -> None:  # noqa: N802
        """Select the components of the meshes selected that are as asked,
        with `mode` 3. The rest is kept for the next call."""
        flags = long_flags("polySelectConstraint", flags)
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
        flags = long_flags("polyNormalPerVertex", flags)
        args = self._or_selected(args)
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
        flags = long_flags("polyCreateFacet", flags)
        made = [polygon_edits.create_facet(self._connections(), args, flags)]
        self.select(made)
        return made

    def xform(self, *args: Any, **flags: Any) -> Any:
        """With `query`, where a transform is in its parent, or in the world
        with `worldSpace`, its translation, rotation, scale, shear, pivots,
        rotate order or matrix. Else set its translation, rotation, scale,
        matrix or rotate order, in the world with `worldSpace`. Matrices are
        in centimetres, as Maya gives them."""
        flags = long_flags("xform", flags)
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
        flags = long_flags(command, flags)
        placing.change(command, self._connections(), self._selection, args, flags)

    def rename(self, *args: Any, **flags: Any) -> str:
        """Rename a node and return its new name. As in Maya, a name a
        sibling has gets the next free number, characters names cannot have
        become `_`, and the shapes of a transform follow unless
        `ignoreShape` is asked."""
        flags = long_flags("rename", flags)
        names = self._node_names()
        words = strings(args)
        first = self._selection.text(names, 0) if len(words) == 1 else None
        if first is not None:
            # The new name of the node selected first
            args = (first, words[0])
        node = edits.rename(self._scene, names, args, flags, self._name_locked)
        if node.type == "animLayer":
            layer_edits.follow_name(self._connections(), node)
        return names.name(node, node.path if node.is_dag else node.name)

    def lockNode(self, *args: Any, **flags: Any) -> list[bool] | None:  # noqa: N802
        """Lock nodes, or unlock them with `lock=False`. With `query`,
        whether they are locked."""
        flags = long_flags("lockNode", flags)
        names = self._node_names()
        args = self._or_selected(args)
        if flags.pop("query", False):
            return nodes.lock_node(names, args, flags, self._name_locked)
        edits.lock_node(names, args, flags, self._name_locked)
        return None

    def listRelatives(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The children of DAG nodes, or their parents, shapes or descendants.
        `None` when there is none, as in Maya."""
        flags = long_flags("listRelatives", flags)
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
        flags = long_flags("listConnections", flags)
        names = self._node_names()
        given = strings(self._or_selected(args))
        words = given
        if any(components.is_component(names, word) for word in given):
            words = components.point_plugs(self._connections(), given)
        return connections.list_connections(self._connections(), tuple(words), flags)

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
        return point_edits.get_attr(self._connections(), args, flags)

    def keyframe(self, *args: Any, **flags: Any) -> Any:
        """With `query`, the times, inputs, values, indices, breakdowns or
        count of the keys of curves, or with `eval` their value at a time.
        Names a curve, a plug a curve drives, or a node one curve drives."""
        flags = long_flags("keyframe", flags)
        if flags.get("selected") and not flags.get("query"):
            raise RuntimeError("Invalid flag combination")
        args, flags = self._keys_asked("keyframe: ", args, flags)
        if flags.get("query"):
            return curves.keyframe_query(self._connections(), args, flags)
        return key_edits.keyframe_edit(self._connections(), args, flags)

    def keyTangent(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the tangent types, tangents, angles, weights and
        locks of the keys of curves, as Maya gives them for each type."""
        flags = long_flags("keyTangent", flags)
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
        flags = long_flags("setKeyframe", flags)
        names = self._node_names()
        args = self._or_selected_keys(args)
        new = self._new_tangents.codes
        return key_edits.set_keyframe(names, self._connections, args, flags, new)

    def bakeResults(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Key plugs over a `time` range with the values they get, on curves
        that replace what drove them. Returns how many plugs."""
        flags = long_flags("bakeResults", flags)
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
        flags = long_flags("cutKey", flags)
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
        flags = long_flags("copyKey", flags)
        args, flags = self._keys_asked("copyKey: ", args, flags)
        self._clips = key_copies.copy_key(self._connections(), args, flags)
        clips = [clip for own in self._clips for clip in own]
        return len([clip for clip in clips if clip.rows])

    def pasteKey(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Paste the keys copied on curves, plugs or nodes, with `option`
        `insert`, `replace`, `replaceCompletely` or `merge`. Returns how many
        plugs."""
        flags = long_flags("pasteKey", flags)
        args, flags = self._keys_asked("", args, flags)
        if flags.pop("selected", None):
            raise NotImplementedError("pasteKey on the curves of the keys selected")
        names = self._node_names()
        return key_copies.paste_key(names, self._connections, self._clips, args, flags)

    def selectKey(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Select the keys `time`, `float` or `index` pick, which key commands
        given no name then act on. `clear` selects none."""
        flags = long_flags("selectKey", flags)
        curves.check_ranges("selectKey: ", flags)
        selected = self._selection.keys
        if not args and selected.curves() and not flags.get("clear"):
            raise NotImplementedError("selectKey of the keys selected")
        args = self._or_selected_keys(args)
        return key_copies.select_key(self._connections(), selected, args, flags)

    def setDrivenKeyframe(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Key plugs on curves `currentDriver` drives, at `driverValue` or
        the driver's value, with `value` or the plug's value. The curves of
        several drivers add up. With `query`, the `driver`, `currentDriver`
        or `driven` plugs."""
        flags = long_flags("setDrivenKeyframe", flags)
        names = self._node_names()
        args = self._or_selected_keys(args)
        if flags.get("query"):
            wiring = self._connections()
            return key_edits.driven_keyframe_query(wiring, args, flags)
        new = self._new_tangents.codes
        return key_edits.set_driven_keyframe(names, self._connections, args, flags, new)

    def setInfinity(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Set the infinity types of curves, or with `query` give them."""
        flags = long_flags("setInfinity", flags)
        args, _ = self._keys_asked("", args, {})
        return key_edits.set_infinity(self._connections(), args, flags)

    def playbackOptions(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The playback range the file sets, `minTime`, `maxTime`,
        `animationStartTime` and `animationEndTime`, given with `query` or
        set."""
        flags = long_flags("playbackOptions", flags)
        return scenes.playback_options(self._node_names(), args, flags)

    def findKeyframe(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The time of the `first`, `last`, `next` or `previous` key of a
        curve, next and previous from the time the file was saved at."""
        flags = long_flags("findKeyframe", flags)
        args, _ = self._keys_asked("", args, {})
        return curves.find_keyframe(self._connections(), args, flags)

    def listAttr(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The attributes of nodes by long name, or those `userDefined`,
        `keyable`, `locked` or `channelBox` pick. `None` when there is none."""
        flags = long_flags("listAttr", flags)
        args = self._or_selected(args)
        return attributes.list_attr(self._node_names(), args, flags, self._connections)

    def attributeQuery(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """What the node type or the file's `addAttr` says of an attribute
        of `node`, its names, type, parent, children, default and limits."""
        flags = long_flags("attributeQuery", flags)
        return attributes.attribute_query(self._node_names(), args, flags)

    def referenceQuery(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """What the scene knows of a reference, named by its reference node,
        its file or one of its nodes. Its file, its reference node, its
        namespace, its nodes and the edits made on it."""
        flags = long_flags("referenceQuery", flags)
        return references.reference_query(self._node_names(), args, flags)

    def sets(self, *args: Any, **flags: Any) -> Any:
        """Make a set named `name` of the nodes given, or of what is
        selected, a shading group with `renderable`. With `addElement`,
        `remove` or `forceElement` change the members of a set, with
        `query` list them, `None` when there is none. Members are nodes or
        components."""
        flags = long_flags("sets", flags)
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
        flags = long_flags("file", flags)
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
        flags = long_flags("filePathEditor", flags)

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
        flags = long_flags("fileInfo", flags)
        if flags.pop("query", False):
            return scenes.file_info(self._scene, args, flags)
        edits.file_info(self._scene, args, flags)
        return None

    def currentTime(self, *args: Any, **flags: Any) -> float:  # noqa: N802
        """The time of the scene in its time unit, given with `query` or
        set."""
        flags = long_flags("currentTime", flags)
        return scenes.current_time(self._connections(), args, flags)

    def currentUnit(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """With `query`, the linear, angle or time unit of the scene."""
        flags = long_flags("currentUnit", flags)
        return scenes.current_unit(self._scene, args, flags)

    # Commands about Maya's session, as a batch session that read the file

    def warning(self, *args: Any, **flags: Any) -> None:
        """Log a warning."""
        session.warning(args, long_flags("warning", flags))

    def error(self, *args: Any, **flags: Any) -> None:
        """Raise `RuntimeError` with the message, as Maya does."""
        session.error(args, long_flags("error", flags))

    def undoInfo(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Undo chunks change nothing, a file has no undo."""
        return session.undo_info(self._scene, args, long_flags("undoInfo", flags))

    def renameAttr(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """Rename an attribute a node's file adds."""
        flags = long_flags("renameAttr", flags)
        return edits.rename_attr(self._scene, self._node_names(), args, flags)

    def aliasAttr(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Give a plug an alias, or with `remove` take one away. With
        `query`, the aliases of a node or the alias of a plug."""
        flags = long_flags("aliasAttr", flags)
        return edits.alias_attr(self._scene, self._node_names(), args, flags)

    def removeMultiInstance(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Remove an element of a multi, with `break` its connections."""
        flags = long_flags("removeMultiInstance", flags)
        edits.remove_multi_instance(self._scene, self._connections(), args, flags)

    def undo(self, *args: Any, **flags: Any) -> None:
        """Refused, edits of a file are not undone."""
        long_flags("undo", flags)
        raise NotImplementedError("undo")

    def redo(self, *args: Any, **flags: Any) -> None:
        """`RuntimeError`, nothing is ever undone."""
        session.redo(args, long_flags("redo", flags))

    def flushUndo(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Nothing to flush."""
        check_flags("flushUndo", long_flags("flushUndo", flags), ())

    def loadPlugin(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Mark plugins loaded for `pluginInfo`, the names loaded now."""
        return self._plugins.load(args, long_flags("loadPlugin", flags))

    def matchTransform(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Put nodes where the last node is in the world, or only match its
        `position`, `rotation`, `scale` or `pivots`."""
        flags = long_flags("matchTransform", flags)
        wiring, args = self._connections(), self._or_selected(args)
        constraints.match_transform(wiring, args, flags)

    def listSets(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The sets an `object` is a member of, the shading groups with
        `type` 1."""
        flags = long_flags("listSets", flags)
        names = self._node_names()
        return set_edits.list_sets(names, self._connections, args, flags)

    def unloadPlugin(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Mark plugins `loadPlugin` added unloaded."""
        return self._plugins.unload(args, long_flags("unloadPlugin", flags))

    def animLayer(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Makes an animation layer, or with `edit` changes its settings,
        gives it plugs or takes some out. With `query`, the layers, the plugs
        and blend nodes of one, its settings, the layers of a plug and the
        curve a layer gives it."""
        flags = long_flags("animLayer", flags)

        def selected() -> list[Node]:
            return [entry.node for entry in self._selection.entries()]

        names = self._node_names()
        return layer_edits.edit_layers(names, self._connections, args, flags, selected)

    def listCameras(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """The camera transforms by name, of a kind with `perspective` or
        `orthographic`."""
        flags = long_flags("listCameras", flags)
        return rig.list_cameras(self._connections(), args, flags)

    def autoKeyframe(self, *args: Any, **flags: Any) -> bool:  # noqa: N802
        """Whether Maya's tools key what they change, off at first."""
        return self._auto_keyframe.run(args, long_flags("autoKeyframe", flags))

    def refresh(self, *args: Any, **flags: Any) -> None:
        """Nothing to draw."""
        handled = ("force", "currentView", "suspend")
        check_flags("refresh", long_flags("refresh", flags), handled)

    def evaluationManager(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The evaluation mode, off as in a batch session."""
        flags = long_flags("evaluationManager", flags)
        return self._evaluation.manager(args, flags)

    def cycleCheck(self, *args: Any, **flags: Any) -> bool:  # noqa: N802
        """Whether Maya warns of cycles, with `evaluation`."""
        return self._evaluation.cycle_check(args, long_flags("cycleCheck", flags))

    def referenceEdit(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Drop the edits the file holds for a reference with `removeEdits`
        and `successfulEdits`, those of a reference node, a node or a plug,
        of one `editCommand` or of all."""
        flags = long_flags("referenceEdit", flags)
        names = self._node_names()
        edit_removal.reference_edit(names, self._connections, args, flags)

    def reference(self, *args: Any, **flags: Any) -> Any:
        """Whether a node comes from a reference, with `isNodeReferenced`."""
        flags = long_flags("reference", flags)
        check_flags("reference", flags, ("query", "isNodeReferenced"))
        if not flags.get("isNodeReferenced"):
            raise NotImplementedError(f"reference with {sorted(flags)}")
        return self.referenceQuery(*args, isNodeReferenced=True)

    def pickWalk(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """Select the node above, below or beside a node, with `direction`."""
        flags = long_flags("pickWalk", flags)
        names = self._node_names()
        return selection.pick_walk(
            names, self._selection, self._or_selected(args), flags
        )

    def objectCenter(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The center of the world bounding box of a node."""
        flags = long_flags("objectCenter", flags)
        return boxes.object_center(self._connections(), self._or_selected(args), flags)

    def scaleKey(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Scale keys in value, mirror them in time, or fit a range of them
        between `newStartTime` and `newEndTime`."""
        flags = long_flags("scaleKey", flags)
        args, flags = self._keys_asked("scaleKey: ", args, flags)
        return key_edits.scale_key(self._connections(), args, flags)

    def filterCurve(self, *args: Any, **flags: Any) -> int:  # noqa: N802
        """Take the jumps out of keyed rotations, the `euler` filter, in the
        range `startTime` and `endTime` give. Other filters are refused."""
        flags = long_flags("filterCurve", flags)
        args = self._or_selected_keys(args)
        return curve_filters.filter_curve(self._connections(), args, flags)

    def _light(self, command: str, args: tuple[Any, ...], flags: dict[str, Any]) -> Any:
        flags = long_flags(command, flags)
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
        return self._interface.help(args, long_flags("help", flags))

    def displayPref(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """`materialLoadingMode` of the viewport, which changes nothing here."""
        return self._interface.display_pref(args, long_flags("displayPref", flags))

    def upAxis(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The axis that points up, `y` at first, which no file keeps."""
        return self._interface.up_axis(args, long_flags("upAxis", flags))

    def selectMode(self, *args: Any, **flags: Any) -> bool:  # noqa: N802
        """Whether tools select objects or components, neither in a batch
        session."""
        return session.select_mode(args, long_flags("selectMode", flags))

    def selectPref(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """`trackSelectionOrder` and `selectTypeChangeAffectsActive`, which
        only Maya's tools read."""
        return self._interface.select_pref(args, long_flags("selectPref", flags))

    def convertUnit(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """A length or an angle given in `fromUnit` as text in `toUnit`, the
        units of the scene for those not given."""
        flags = long_flags("convertUnit", flags)
        return scenes.convert_unit(self._scene, args, flags)

    def sound(self, *args: Any, **flags: Any) -> Any:
        """Make an `audio` node from `file`, `offset` and `name`. With `edit`,
        its `file`, `offset`, `sourceStart`, `sourceEnd`, `endTime`, `mute`
        and `name`. With `query`, one of them or its `length` in frames."""
        flags = long_flags("sound", flags)
        return sounds.sound(
            self._node_names(), self._connections, args, flags, self._name_locked
        )

    def internalVar(self, *args: Any, **flags: Any) -> str:  # noqa: N802
        """`userTmpDir`, the folder of temporary files."""
        return session.internal_var(args, long_flags("internalVar", flags))

    def hilite(self, *args: Any, **flags: Any) -> None:
        """Mark nodes as hilited, with `replace`, `toggle` and `unHilite`.
        `ls -hilite` lists them."""
        flags = long_flags("hilite", flags)
        names = self._node_names()
        self._hilited.run(names, self._or_selected(args), flags, self._selection)

    def editRenderLayerGlobals(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """The current render layer with `currentRenderLayer`, the default
        one."""
        flags = long_flags("editRenderLayerGlobals", flags)
        return scenes.render_layer_globals(self._node_names(), flags)

    def colorManagementPrefs(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """How the scene manages colours, from `defaultColorMgtGlobals`. An
        edit turns colour management or the output transform on or off."""
        flags = long_flags("colorManagementPrefs", flags)
        return scenes.color_management_prefs(self.getAttr, self.setAttr, flags)

    def displaySmoothness(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Show meshes rough to fine with `polygonObject` 1 to 3, those at
        or under the nodes."""
        flags = long_flags("displaySmoothness", flags)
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
        flags = long_flags("dgdirty", flags)
        scenes.dirty(self._node_names(), self._connections(), args, flags)

    def evalDeferred(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Call a callable at once."""
        session.eval_deferred(args, long_flags("evalDeferred", flags))

    def about(self, *args: Any, **flags: Any) -> Any:
        """With `version`, the Maya the file was saved with, with `batch`
        True."""
        return session.about(self._scene, args, long_flags("about", flags))

    def optionVar(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Preferences of the session, none at first, an unknown one 0."""
        return self._preferences.option_var(args, long_flags("optionVar", flags))

    def pluginInfo(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the plugins the file requires, loaded, and their
        versions."""
        return session.plugin_info(self._plugins, args, long_flags("pluginInfo", flags))

    # Queries of rigs

    def skinCluster(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the influences, geometry and settings of a skin
        cluster, named or found in the history of a geometry."""
        flags = long_flags("skinCluster", flags)
        if not flags.get("edit") and not flags.get("query"):
            joint, made = skin_edits.bind(
                self._node_names(), self._connections, args, flags
            )
            self._selection.take(joint)
            return made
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
                        self.select(words, add=True)
            return None
        return rig.skin_cluster(self._connections(), self._or_selected(args), flags)

    def skinPercent(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the weights of a vertex, for every influence with
        `value` or for one `transform`."""
        flags = long_flags("skinPercent", flags)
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

    def scaleConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the targets and weight names of a constraint."""
        return self._constraint("scaleConstraint", args, flags)

    def _constraint(
        self, command: str, args: tuple[Any, ...], flags: dict[str, Any]
    ) -> Any:
        flags = long_flags(command, flags)
        if flags.get("query"):
            return rig.constraint(
                command, self._connections(), self._or_selected(args), flags
            )
        names = self._node_names()
        args = nodes.spread(names, args)
        return constraint_edits.constrain(
            names, self._connections, command, args, flags
        )

    def cluster(self, *args: Any, **flags: Any) -> list[str] | None:
        """A cluster of meshes or of some of their vertices, of none with
        `ignoreSelected`, its handle selected. With `edit`, more meshes for it
        with `geometry`, and with `query` the shapes it deforms."""
        flags = long_flags("cluster", flags)
        if flags.get("query"):
            return deformer_edits.deformer_query(self._connections(), args, flags)
        if flags.get("edit"):
            deformer_edits.add_to_cluster(
                self._node_names(), self._connections, args, flags
            )
            return None
        names = self._node_names()
        selected = tuple(self._selection.texts(names))
        handle, made = deformer_edits.cluster(
            names, self._connections, nodes.spread(names, args), selected, flags
        )
        self._selection.take(handle)
        return made

    def lattice(self, *args: Any, **flags: Any) -> list[str]:
        """A lattice and its base on a mesh with no history, on what is
        selected unless `ignoreSelected`, or on nothing, the lattice selected.
        With `query`, the shapes one deforms with `geometry`."""
        flags = long_flags("lattice", flags)
        if flags.get("query"):
            return deformer_edits.deformer_query(self._connections(), args, flags)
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
        flags = long_flags(command, flags)
        if args:
            raise NotImplementedError(f"{command} of the objects given")
        holder, made = make(self._node_names(), self._connections, flags)
        self._selection.take(holder)
        return made

    def polyColorPerVertex(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Colour the vertices of a mesh with no history, or with `query`
        the colour of one vertex."""
        flags = long_flags("polyColorPerVertex", flags)
        return mesh_edits.color_per_vertex(self._connections(), args, flags)

    def reorderDeformers(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Put a deformer right after another in the chain of a mesh."""
        flags = long_flags("reorderDeformers", flags)
        deformer_edits.reorder_deformers(
            self._node_names(), self._connections, args, flags
        )

    def deltaMush(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """A delta mush on a mesh with no history."""
        flags = long_flags("deltaMush", flags)
        args = self._or_selected(args)
        names = self._node_names()
        made = deformer_edits.delta_mush(names, self._connections, args, flags)
        # Maya selects the deformer
        self._selection.take(self._node_names().one(made[0])[0])
        return made

    def deformer(self, *args: Any, **flags: Any) -> Any:
        """A deformer of a `type` on a mesh with no history, a delta mush, or
        with `query` the shapes a deformer gives their geometry. With `edit`,
        meshes given to a deformer or taken from it with `remove`."""
        flags = long_flags("deformer", flags)
        if flags.get("edit"):
            deformer_edits.deformer_edit(
                self._node_names(), self._connections, args, flags
            )
            return None
        if flags.get("query"):
            return deformer_edits.deformer_query(self._connections(), args, flags)
        args = self._or_selected(args)
        names = self._node_names()
        return deformer_edits.delta_mush(
            names, self._connections, args, flags, "deformer"
        )

    def percent(self, *args: Any, **flags: Any) -> list[float] | None:
        """Set the weight a cluster or a delta mush gives vertices to
        `value`, or query them."""
        flags = long_flags("percent", flags)
        if len(args) == 1:
            args += tuple(self._selection.texts(self._node_names()))
        return deformer_edits.percent(
            self._node_names(), self._connections(), args, flags
        )

    def copySkinWeights(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Copy weights between the skin clusters of meshes whose points are
        in the same places."""
        flags = long_flags("copySkinWeights", flags)
        skin_edits.copy_skin_weights(self._connections(), args, flags)

    def poleVectorConstraint(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Make a pole vector constraint of an IK handle to targets, or with
        `query` its targets and weight names."""
        return self._constraint("poleVectorConstraint", args, flags)

    def ikHandle(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the joints, effector and solver of an IK handle, or
        with `edit` turn handles on or off."""
        flags = long_flags("ikHandle", flags)
        if not flags.get("query") and not flags.get("edit") and not args:
            handle, made = ik_edits.ik_handle(
                self._node_names(), self._connections, flags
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
        flags = long_flags("joint", flags)
        if flags.get("query"):
            return rig.joint(self._connections(), self._or_selected(args), flags)
        if flags.get("edit"):
            return rig.edit_joint(self._connections(), self._or_selected(args), flags)
        if args:
            raise NotImplementedError("joint of names with no edit")
        names = self._node_names()
        selected = [e.node for e in self._selection.entries() if not e.rest]
        node = rig.make_joint(names, self._connections, selected, flags)
        self._selection.take(node)
        return names.name(node)

    def camera(self, *args: Any, **flags: Any) -> Any:
        """With `query`, the lens, film back and clipping of a camera."""
        flags = long_flags("camera", flags)
        if not args and not flags.get("query") and not flags.get("edit"):
            names = self._node_names()
            made = rig.make_camera(names, self._connections, flags)
            # Maya selects the transform of the new camera
            self._selection.take(names.one(made[0])[0])
            return made
        return rig.camera(self._connections(), self._or_selected(args), flags)

    def blendShape(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the targets, weights and envelope of a blend shape."""
        flags = long_flags("blendShape", flags)
        if not flags.get("query"):
            names = self._node_names()
            args = nodes.spread(names, args)
            return deformer_edits.blend_shape(names, self._connections, args, flags)
        return rig.blend_shape(self._connections(), self._or_selected(args), flags)

    def transformLimits(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """With `query`, the limits of a transform and whether they are on."""
        flags = long_flags("transformLimits", flags)
        return rig.transform_limits(self._connections(), self._or_selected(args), flags)

    def listHistory(self, *args: Any, **flags: Any) -> list[str] | None:  # noqa: N802
        """The nodes upstream of nodes, or downstream with `future`, the node
        first. A transform stands for its shape unless `leaf` is off."""
        flags = long_flags("listHistory", flags)
        args = self._or_selected(args)
        return history.list_history(self._connections(), args, flags)

    def curve(self, *args: Any, **flags: Any) -> str:
        """A NURBS curve through `point`, of `degree`, under a transform named
        `name` or `curve1`, and select it."""
        flags = long_flags("curve", flags)
        names = self._node_names()
        node = shape_edits.curve(names, self._connections, args, flags)
        self._selection.take(node)
        return names.name(node)

    def reverseCurve(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Turn a curve with no history end for end."""
        flags = long_flags("reverseCurve", flags)
        selected = self._selection.texts(self._node_names())
        found = curve_edits.reverse_curve(self._connections(), args, selected, flags)
        self.select(clear=True)
        return found

    def closeCurve(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Close a curve with no history, its first points repeated, or open
        one that is closed. A curve of a degree above 1 needs `preserveShape`
        off."""
        flags = long_flags("closeCurve", flags)
        selected = self._selection.texts(self._node_names())
        found = curve_edits.close_curve(self._connections(), args, selected, flags)
        self.select(clear=True)
        return found

    def reverseSurface(self, *args: Any, **flags: Any) -> list[str]:  # noqa: N802
        """Turn a surface with no history around, or put u in place of v,
        after `direction`."""
        flags = long_flags("reverseSurface", flags)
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
        flags = long_flags("polyToCurve", flags)
        words = self._or_selected(args)
        wiring = self._connections()
        made = [nurbs_edits.poly_to_curve(wiring, words, flags, not args)]
        self.select(made)
        return made

    def pointOnSurface(self, *args: Any, **flags: Any) -> list[float]:  # noqa: N802
        """Where a surface is in the world at `parameterU` and `parameterV`, or
        its normal or a tangent there."""
        flags = long_flags("pointOnSurface", flags)
        args = self._or_selected(args)
        return nurbs_edits.point_on_surface(self._connections(), args, flags)

    def arclen(self, *args: Any, **flags: Any) -> float:
        """The length of a curve in the world."""
        flags = long_flags("arclen", flags)
        selected = self._selection.texts(self._node_names())
        return curve_edits.arclen(self._connections(), args, selected, flags)

    def makeIdentity(self, *args: Any, **flags: Any) -> None:  # noqa: N802
        """Reset the placing values of transforms, or with `apply` freeze
        them into the curves and surfaces under them."""
        flags = long_flags("makeIdentity", flags)
        geometry_edits.make_identity(
            self._connections(), self._or_selected(args), flags
        )

    def reorder(self, *args: Any, **flags: Any) -> None:
        """Move DAG nodes among their siblings, to the `front`, the `back`,
        or by `relative` places."""
        flags = long_flags("reorder", flags)
        display.reorder(self._node_names(), self._or_selected(args), flags)

    def duplicate(self, *args: Any, **flags: Any) -> list[str]:
        """Copy nodes with what is under them, their values and their set
        memberships, under the same parent, named `name` or after them. A
        shape copies its transform. Returns the copies, shapes left out."""
        flags = long_flags("duplicate", flags)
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
        flags = long_flags("expression", flags)
        return expressions.expression(self._scene, self._connections(), args, flags)

    def instance(self, *args: Any, **flags: Any) -> list[str]:
        """New transforms named `name` or after the nodes, under the same
        parents, holding the children of the nodes as instances. A shape
        instances its transform. Made from the selection, they are selected."""
        flags = long_flags("instance", flags)
        given = self._or_selected(args)
        wiring = self._connections()
        made, copies = duplicate.instance(self._scene, wiring, given, flags)
        self._selection.follow(copies)
        return [node.name for node in made]

    def namespace(self, *args: Any, **flags: Any) -> Any:
        """Add (`addNamespace` under `parent`), set (`setNamespace`), rename,
        move (`moveNamespace`) and remove namespaces, or tell whether one
        `exists`. Nodes made or renamed after `setNamespace` go in it."""
        flags = long_flags("namespace", flags)
        names = self._node_names()

        def delete(words: tuple[str, ...]) -> None:
            node_removal.delete(self._scene, self._connections(), words, {})

        return spaces.namespace(self._scene, names, delete, args, flags)

    def namespaceInfo(self, *args: Any, **flags: Any) -> Any:  # noqa: N802
        """Every namespace of the scene, with `listOnlyNamespaces` and
        `recurse`, or with `currentNamespace` the root one."""
        flags = long_flags("namespaceInfo", flags)
        return scenes.namespace_info(self._node_names(), args, flags)
