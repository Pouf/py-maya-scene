"""Commands that remove nodes and connections, `delete` with what Maya takes
away along with a node, and what stays as it was."""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

from ..attribute_paths import leaf_name, root_name
from ..dag_paths import last_name, parent_path
from ..models import referencing
from ..models.rename import edited_nodes
from ..resolvers.attribute_specs import NUMBER_KINDS
from ..resolvers.default_nodes import default_node_names
from ..resolvers.file_attributes import maya_year, type_chain
from ..resolvers.type_details import creation
from . import layers
from .attributes import _drivers
from .components import is_component
from .connections import CONVERSIONS, before_conversion, instanced
from .creators import Created
from .curves import curves_of
from .edits import (
    _kept,
    _unwire,
    connect_attr,
    delete_attr,
    disconnect_attr,
    drop_targets,
    redrive,
    two_plugs,
    write_kept,
)
from .flags import check_flags, strings
from .geometry import geometry_into, history, keep_made
from .nodes import (
    _intermediate,
    check_there,
    first_of,
    is_a,
    is_startup,
    makes_member,
    obj_exists,
    owner,
)

if TYPE_CHECKING:
    from typing import Container

    from ..models.attribute import Attribute
    from ..models.node import Node
    from ..models.scene import Scene
    from .connections import Plug, Wiring
    from .geometry import History
    from .names import Named, Names

log = logging.getLogger(__name__)


def _keying(wiring: Wiring, node: Node, word: str, flags: dict[str, Any]) -> list[Node]:
    """The animation curves `delete -channels` takes for a node or for a
    plug of it, those the key commands mean by the word. `staticChannels` keeps to the curves
    whose keys all hold one value. `timeAnimationCurves` off leaves the
    curves of time, `unitlessAnimationCurves` off the driven keys."""
    found: list[Node] = []
    if is_a(node, "animCurve"):
        # Maya deletes nothing for a curve named itself
        return found
    for curve in curves_of(wiring, [word], ordered=False):
        if curve.timed and flags.get("timeAnimationCurves") is False:
            continue
        if not curve.timed and flags.get("unitlessAnimationCurves") is False:
            continue
        if flags.get("staticChannels"):
            for pair in curve.types:
                if "fixed" in pair:
                    raise NotImplementedError(
                        f"delete -staticChannels with {curve.name}"
                    )
            if len(set(curve.values)) > 1:
                continue
        _, driven = wiring.ends(curve.node)
        if any(plug.node.type == "pairBlend" for plug in driven):
            # Maya leaves the keys that go into a blend
            continue
        if any(plug.node.attr(instanced(plug)).locked for plug in driven):
            continue
        if curve.node not in found:
            found.append(curve.node)
    for source in wiring.ends(node)[0]:
        if before_conversion(wiring, source).node.type == "blendWeighted":
            raise NotImplementedError(
                f"delete of the channels of {node.name}, with driven keys added up"
            )
    return found


def _input_gone(
    wiring: Wiring, plug: Attribute, word: str
) -> tuple[str | None, Node | None]:
    """What `delete -inputConnectionsAndNodes` does for the plug `word`
    names, the plug to disconnect from it and the node to delete, None
    where there is none. The node that drives the plug goes when it is
    outside the DAG and drives nothing else. A conversion on the way goes
    with the connection."""
    found = wiring.into(plug)
    if found is None:
        return None, None
    driver = found[1]
    through = driver.node.type in CONVERSIONS
    if through:
        sources, _ = wiring.ends(driver.node)
        if len(sources) != 1:
            raise NotImplementedError(f"delete of what drives {word}")
        driver = sources[0]
    node = driver.node
    outputs = 0
    for _, source, _ in wiring.entries(node):
        if source.node is node:
            outputs += 1
    if node.is_dag or outputs > 1:
        return wiring.name(driver), None
    for _, source, destination in wiring.entries(node):
        if destination.node is node and not source.node.is_dag:
            # Maya keeps what drives that node, a plain delete may not
            raise NotImplementedError(
                f"delete of what drives {word}, the driven {node.name}"
            )
    return (wiring.name(driver) if through else None), node


# The flags of `delete` for what is around the nodes named
_AROUND = ("constraints", "channels", "staticChannels")


def _constraining(wiring: Wiring, node: Node) -> list[Node]:
    """The constraints that drive a node or take it for a target, without
    those connected to a plug of it that is locked, which Maya leaves."""
    found: list[Node] = []
    held: list[Node] = []
    for _, source, destination in wiring.entries(node):
        own, other = source, destination.node
        if destination.node is node:
            own, other = destination, source.node
            if other.type == "pairBlend":
                # Maya deletes the node itself
                raise NotImplementedError(
                    f"delete of the constraints of {node.name}, blended by {other.name}"
                )
        if is_a(other, "constraint"):
            if other not in found:
                found.append(other)
            if node.attr(instanced(own)).locked:
                held.append(other)
    for other in held:
        log.warning(
            "Skipping deletion of '%s' due to locked attributes.",
            wiring.names.name(other),
        )
    return [other for other in found if other not in held]


def _around(
    wiring: Wiring, node: Node, word: str, flags: dict[str, Any]
) -> list[Named]:
    """The constraints and the curves `delete` takes for a node or a plug,
    by its flags."""
    names = wiring.names
    found: list[Node] = []
    if flags.get("constraints"):
        found += _constraining(wiring, node)
    if flags.get("channels") or flags.get("staticChannels"):
        found += _keying(wiring, node, word, flags)
    return [names.one(names.name(other)) for other in found]


def _named_alone(wiring: Wiring, word: str, flags: dict[str, Any]) -> list[Named]:
    """What `delete` takes for a node named alone, the node or by a flag
    what is around it."""
    names = wiring.names
    picked = names.picked(word)
    found: list[Named] = []
    if any(flags.get(flag) for flag in _AROUND):
        for node, _ in picked:
            found += _around(wiring, node, names.name(node), flags)
    elif flags.get("inputConnectionsAndNodes"):
        # Maya leaves a transform and what drives it as they are
        for node, _ in picked:
            if not node.is_transform:
                raise NotImplementedError(f"delete of what drives {word}")
    else:
        found = picked
    return found


def _delete_history(scene: Scene, wiring: Wiring, args: tuple[Any, ...]) -> None:
    """`delete -constructionHistory`. A shape with no history stays as it
    is. A shape one creator node makes keeps the geometry and the component
    tags the creator gives it, and the creator goes unless it makes another
    shape. A deformed shape keeps its points, and its deformers go with the
    shape they took the geometry of. Other histories are refused, Maya keeps
    what they compute."""
    names = wiring.names
    found: dict[int, tuple[Node, History]] = {}
    for word in strings(args):
        if "." in word and obj_exists(names, (word,)):
            # Maya passes over plugs and components
            continue
        for node, _ in names.picked(word):
            # Maya deletes the history of every shape under the node
            shapes = [node]
            if node.is_dag:
                shapes = [b for b in scene._subtree(node) if b._is_shape]
            for shape in shapes:
                given = history(wiring, shape)
                if given is None:
                    continue
                if given.plug.locked:
                    into = wiring.into(given.plug)
                    assert into is not None  # its history was found through it
                    log.warning(
                        "Skipping '%s'. History plug is locked.",
                        names.name(into[1].node),
                    )
                    continue
                if shape.is_referenced:
                    raise NotImplementedError(
                        f"delete of the history of {shape.name}, of a referenced file"
                    )
                found[id(shape)] = (shape, given)
    gone = _going(wiring, list(found.values()))
    if gone:
        # Refused before anything changes
        removal = _Removal(scene, wiring)
        removal.doom(gone)
        removal.empty({id(node) for node in gone})
        for node in removal.doomed.values():
            if node.locked or node.is_referenced:
                raise NotImplementedError(f"delete of a history with {node.name}")
            if node.type == "objectSet" and wiring.driver(node, "ub") is None:
                # Maya leaves it empty
                raise NotImplementedError(f"delete of a history, and of {node.name}")
        for position, (_, destination) in list(removal.cut.items()):
            if id(destination.node) in found:
                del removal.cut[position]
        _keeping(scene, wiring, removal)
    for shape, given in found.values():
        into = wiring.into(given.plug)
        assert into is not None  # its history was found through it
        _unwire(scene, wiring, into[0], given.plug, keep=False)
        keep_made(shape, given.created, given.rest)
        skinned = any(maker.type == "skinCluster" for maker in given.makers)
        if skinned and shape.type == "mesh":
            _unlock(shape.parent)
    for node in gone:
        if node.type == "wire":
            # The curves it finds at rest stay, as they do not when it is deleted
            rests = []
            for position, _, destination in wiring.entries(node):
                if root_name(destination.attribute) in ("bw", "baseWire"):
                    rests.append(position)
            wiring.cut(rests)
    if gone:
        delete(scene, wiring, tuple(names.name(node) for node in gone), {})


def _unlock(holder: Node | None) -> None:
    """Unlock what binding a skin locks of the transform of a mesh. Maya
    leaves that of a curve or surface locked."""
    if holder is None:
        return
    for name in ("t", "r", "s"):
        for axis in ("", "x", "y", "z"):
            plug = holder.attr(name + axis)
            if plug.locked:
                plug.locked = False


def _going(wiring: Wiring, found: list[tuple[Node, History]]) -> list[Node]:
    """The nodes that go with the history of the shapes of `found`, and the
    shapes deformers took the geometry of. A creator stays when it makes
    another shape, and so does a deformer alone, with the geometry it takes
    from Maya 2025 on."""
    shapes = [shape for shape, _ in found]
    nodes: list[Node] = []
    for shape, given in found:
        for node in given.makers:
            if node not in nodes:
                nodes.append(node)
        original = given.original
        if original is not None and original.parent is shape.parent:
            if _intermediate(original) and original not in nodes:
                nodes.append(original)
    read: dict[int, Node] = {}
    for node in nodes:
        for _, source, destination in wiring.entries(node):
            taker = destination.node
            if source.node is not node or taker in nodes or taker in shapes:
                continue
            if node.type == "groupId" or root_name(source.attribute) not in _GIVING:
                continue
            read[id(node)] = taker
    stay: list[Node] = []
    for _, given in found:
        for node in given.makers:
            if id(node) not in read or node in stay:
                continue
            stay.append(node)
            if node is given.creator:
                continue
            year = maya_year(node.scene.version)
            if len(given.makers) > 1 or 2023 <= year < 2025:
                raise NotImplementedError(
                    f"delete of a history with {node.name}, "
                    f"which {read[id(node)].name} reads"
                )
            if year >= 2025 and given.original is not None:
                stay.append(given.original)
    for node in nodes:
        if id(node) in read and node not in stay:
            raise NotImplementedError(
                f"delete of a history with {node.name}, "
                f"which {read[id(node)].name} reads"
            )
    return [node for node in nodes if node not in stay]


# The plugs nodes and shapes give geometry through
_GIVING = (
    "og", "outputGeometry", "o", "outMesh", "w", "worldMesh", "out", "output",
    "ws", "worldSpace", "l", "local", "oc", "outputCurve",
)  # fmt: skip


def discard(scene: Scene, wiring: Wiring, node: Node) -> None:
    """Remove a node a refused command made and its connections. What it
    drove has the value it had before."""
    wiring.cut([position for position, _, _ in wiring.entries(node)])
    scene._remove_nodes([node])


def _protected(scene: Scene, node: Node) -> bool:
    """Whether Maya refuses to delete the node, one every scene has or one
    of a referenced file."""
    if node.is_referenced or is_startup(node):
        return True
    return node.name in default_node_names(scene.version)


def _element(plug: Plug) -> str | None:
    """The object group a plug is in, an element Maya drops with the first
    of its connections that goes."""
    attribute = instanced(plug)
    position = attribute.find(".og[")
    if not attribute.startswith("iog[") or position < 0:
        return None
    return attribute[: attribute.index("]", position) + 1]


def drop_groups(node: Node, elements: set[str]) -> None:
    """Remove object groups of a shape (`iog[0].og[1]`) from the file."""
    for record in node._record.attributes():
        name = record.name
        for element in elements:
            # Files leave the index off the first instance
            for prefix in (element, element.replace("iog[0]", "iog", 1)):
                if name == prefix or name.startswith(f"{prefix}."):
                    node._record.remove_records([record])
    node._forget_attributes()


# The plugs of the deformers that go with what drives them
_HANDLED = {
    "cluster": ("x", "clusterXforms"),
    "ffd": ("dlp", "deformedLatticePoints"),
    "nonLinear": ("ma", "matrix"),
    "softMod": ("ma", "matrix", "x", "softModXforms"),
}


# The plugs with an element for each path of a node
_BY_PATH = ("wm", "wim", "pm", "pim", "xm", "w", "ws", "wl", "wp")


class _Removal:
    """The nodes and connections a `delete` takes away."""

    def __init__(self, scene: Scene, wiring: Wiring) -> None:
        self.scene = scene
        self.wiring = wiring
        self.doomed: dict[int, Node] = {}
        # Places of the connections that go, in the wiring
        self.cut: dict[int, tuple[Plug, Plug]] = {}
        # Object groups that go on nodes that stay, by node
        self.dropped: dict[int, tuple[Node, set[str]]] = {}
        # Nodes that stay so far and lost an input, an output
        self._lost: dict[int, list[Any]] = {}
        # Connections made around the deformers that go
        self.linked: list[tuple[Plug, Plug]] = []
        # The nodes that leave one of their two parents, with the place of
        # the path they lose
        self.leaving: list[tuple[Node, int]] = []

    def doom(self, nodes: list[Node]) -> None:
        """Take the nodes away, and the nodes Maya deletes with them."""
        pending = []
        for node in nodes:
            if id(node) not in self.doomed:
                self.doomed[id(node)] = node
                pending.append(node)
        while pending or self._lost:
            for node in pending:
                for position, source, destination in self.wiring.entries(node):
                    self._cut(position, source, destination)
            pending = []
            lost, self._lost = self._lost, {}
            for lost_input, lost_output, node in lost.values():
                if id(node) in self.doomed:
                    continue
                if not self._goes(node, lost_input, lost_output):
                    continue
                if lost_output and self._bypassed(node):
                    continue
                for below in self.scene._subtree(node):
                    if id(below) not in self.doomed:
                        self.doomed[id(below)] = below
                        pending.append(below)

    def leave(self, child: Node, path: str) -> None:
        """Take a node with two parents out of the one above `path`, and out
        of the sets by that path."""
        name = f"delete of {path}, an instance"
        if len(child.paths) != 2 or child.is_referenced or path not in child.paths:
            raise NotImplementedError(name)
        if any(self.scene._edits_mentioning({child.name})):
            raise NotImplementedError(f"{name} a reference edit names")
        index = child.paths.index(path)
        self.leaving.append((child, index))
        kept = self.scene._find(parent_path(child.paths[1 - index]))
        if child.parent is not kept and kept is not None:
            # The node goes from an added parent to its only one, where Maya
            # leaves it among its siblings
            siblings = self.scene._child_nodes(kept)
            if any(n.is_referenced for n in siblings[siblings.index(child) :]):
                raise NotImplementedError(f"{name} before referenced nodes")
        subtree = self.scene._subtree(child)
        for below in subtree:
            if len(below.paths) != 2:
                raise NotImplementedError(f"{name} with others under it")
            for position, source, destination in self.wiring.entries(below):
                for plug in (source, destination):
                    root = root_name(instanced(plug))
                    if plug.node is below and root in _BY_PATH:
                        raise NotImplementedError(f"{name} whose {plug} is connected")
                if source.node is not below or not makes_member(source, destination):
                    continue
                if _element(source) is not None:
                    raise NotImplementedError(f"{name} with components in a set")
                if instanced(source) == f"iog[{index}]":
                    self._cut(position, source, destination)
        for below in subtree:
            self._lost.pop(id(below), None)

    def _cuts(self, node: Node, plugs: tuple[str, ...], into: bool) -> bool:
        """Whether a connection that goes into one of these plugs of a node,
        or out of one into a lattice deformer."""
        for position, source, destination in self.wiring.entries(node):
            if position not in self.cut:
                continue
            if into and destination.node is node:
                if root_name(destination.attribute) in plugs:
                    return True
            elif not into and source.node is node and destination.node.type == "ffd":
                if root_name(source.attribute) in plugs:
                    return True
        return False

    def _base_wire(self, curve: Node) -> bool:
        """Whether a curve is where a wire that goes finds one at rest."""
        for position, source, destination in self.wiring.entries(curve):
            if position in self.cut and source.node is curve:
                if destination.node.type == "wire":
                    return root_name(destination.attribute) in ("bw", "baseWire")
        return False

    def _bypassed(self, node: Node) -> bool:
        """Whether a node gives its geometry to a deformer that goes, whose
        own goes to a node that stays."""
        pending = [node]
        while pending:
            current = pending.pop()
            for _, source, destination in self.wiring.entries(current):
                other = destination.node
                if source.node is not current or id(other) not in self.doomed:
                    continue
                if other.type != "groupParts" and not is_a(other, "geometryFilter"):
                    continue
                if leaf_name(destination.attribute) not in ("ig", "inputGeometry"):
                    continue
                for _, given, taker in self.wiring.entries(other):
                    if given.node is not other or id(taker.node) in self.doomed:
                        continue
                    if root_name(given.attribute) in ("og", "outputGeometry"):
                        return True
                pending.append(other)
        return False

    def bypass(self, source: Plug) -> Plug | None:
        """The plug Maya connects in place of one of a deformer that goes,
        the geometry the deformers that go took."""
        while id(source.node) in self.doomed:
            node = source.node
            if node.type != "groupParts" and not is_a(node, "geometryFilter"):
                return None
            if root_name(source.attribute) not in ("og", "outputGeometry"):
                return None
            found = geometry_into(self.wiring, source)
            if found is None:
                return None
            source = found[1]
        return source

    def empty(self, asked: set[int]) -> None:
        """Take away the transforms left with nothing under them by the
        constraints and the shapes that go without being `asked`, and those
        above them."""
        found: list[Node] = []
        for node in self.doomed.values():
            if id(node) in asked:
                continue
            if not (node._is_shape or is_a(node, "constraint")):
                continue
            above = node.parent
            while above is not None and id(above) not in self.doomed:
                if above.type not in ("transform", "fosterParent") or above.locked:
                    break
                if not all(id(b) in self.doomed or b in found for b in above.children):
                    break
                found.append(above)
                above = above.parent
        if found:
            # Constraints on these may go in turn
            self.doom(found)
            self.empty(asked)

    def _cut(self, position: int, source: Plug, destination: Plug) -> None:
        if position in self.cut:
            return
        self.cut[position] = (source, destination)
        if source.node is destination.node:
            return
        for side, plug in enumerate((destination, source)):
            node = plug.node
            if id(node) in self.doomed:
                continue
            entry = self._lost.setdefault(id(node), [False, False, node])
            entry[side] = True
            element = _element(plug)
            if element is None:
                continue
            # The object group goes, with its other connections
            self.dropped.setdefault(id(node), (node, set()))[1].add(element)
            for other, start, end in self.wiring.entries(node):
                for own in (start, end):
                    if own.node is node and _element(own) == element:
                        self._cut(other, start, end)

    def _goes(self, node: Node, lost_input: bool, lost_output: bool) -> bool:
        """Whether Maya deletes a node that lost connections to deleted nodes."""
        scene = self.scene
        made = creation(node.type, scene.version)
        if made is None or node.locked or _protected(scene, node):
            return False
        if node.type == "ikHandle" and self.wiring.driver(node, "hsj", "hee"):
            # It goes with its start joint, its effector or its solver
            return self._cuts(node, ("hsj", "hee", "hsv"), True)
        if node.type == "reference":
            return False
        if node.type == "nurbsCurve":
            return lost_output and self._base_wire(node)
        inputs = outputs = members = targets = joints = curves = shapes = 0
        for position, source, destination in self.wiring.entries(node):
            if position in self.cut or source.node is destination.node:
                continue
            if source.node is node:
                outputs += 1
                shapes += root_name(source.attribute) in ("og", "outputGeometry")
                continue
            inputs += 1
            if makes_member(source, destination):
                members += 1
            root = root_name(destination.attribute)
            if root == "tg":
                targets += 1
            elif root in ("m", "ma"):
                joints += 1
            elif root in ("dw", "deformedWire"):
                curves += 1
        chain = type_chain(node.type, scene.version)
        if "animBlendNodeBase" in chain:
            # The blend node of an animation layer goes with the plug it
            # drives, its link to the layer aside, and its curves after it
            for position, source, _ in self.wiring.entries(node):
                if position in self.cut or source.node is not node:
                    continue
                if source.attribute not in ("msg", "message"):
                    return False
            return lost_output
        if "objectSet" in chain:
            # A set goes with its last member
            return made.input_lost != "-" and not members
        if node.type == "dagPose":
            # A bind pose stays while it holds a joint
            return not joints
        if node.type == "skinCluster" and lost_input:
            if not joints:
                return True
            # It stays while it holds a joint, with no geometry too
            lost_input = False
        if node.type == "wire" and lost_input and not curves:
            if self._cuts(node, ("dw", "deformedWire"), True):
                return True
        if node.type == "nonLinear" and lost_output and not shapes:
            # What it gives its handle does not keep it
            return True
        if node.type in _HANDLED and lost_input:
            # A deformer goes with its handle or its lattice
            if self._cuts(node, _HANDLED[node.type], True):
                return True
        if node.type in ("lattice", "baseLattice") and lost_output:
            return not outputs and self._cuts(node, ("wl", "lo", "wm"), False)
        if "constraint" in chain:
            # A constraint goes with its last target only
            return lost_input and made.input_lost != "-" and not targets
        if lost_input and made.input_lost != "-":
            if not inputs or (made.input_lost == "2" and not outputs):
                return True
        if lost_output and made.output_lost != "-":
            if not outputs or (made.output_lost == "2" and not inputs):
                return True
        return False


def _plan(
    scene: Scene, wiring: Wiring, targets: list[Named], by_name: bool
) -> tuple[_Removal, list[tuple[Attribute, Any]]] | None:
    """What `delete` takes away and what the plugs that stay keep, after
    every refusal. None when it takes nothing away. `by_name` is off for
    nodes a flag found."""
    names = wiring.names
    removal = _Removal(scene, wiring)
    locked = None
    protected = False
    roots = []
    kept = []
    for node, path in targets:
        if _protected(scene, node):
            if node.type == "reference":
                locked = locked or names.name(node, path)
            else:
                protected = True
            continue
        if node.locked:
            locked = locked or names.name(node, path)
            continue
        subtree = scene._subtree(node)
        held = False
        for below in subtree[1:]:
            held = held or below.locked or _protected(scene, below)
        if held:
            # Maya leaves a node that has locked children, and what is named
            # under it, and raises nothing
            kept.append(node.path)
            continue
        roots.append(node)
    roots = [
        node for node in roots if not any(node.path.startswith(f"{p}|") for p in kept)
    ]
    staying = _staying(scene, removal, roots)
    for node in roots:
        if id(node) not in removal.doomed:
            subtree = scene._subtree(node)
            removal.doom([below for below in subtree if id(below) not in staying])
    if not removal.doomed:
        # Maya raises for a locked node only when no node it keeps silently came too
        if locked is not None and not protected:
            raise RuntimeError(f"Cannot delete locked node '{locked}'.")
        return None
    removal.empty({id(node) for node, _ in targets} if by_name else set())
    for node in removal.doomed.values():
        if node.type == "reference":
            raise NotImplementedError(f"delete of the reference node {node.name}")
    return removal, _keeping(scene, wiring, removal)


def _staying(scene: Scene, removal: _Removal, roots: list[Node]) -> set[int]:
    """The ids of the nodes under nodes to delete that another parent keeps,
    once they are set to leave the one that goes."""
    instanced_nodes = scene._instance_parents()
    if not instanced_nodes:
        return set()
    gone = []
    for root in roots:
        if id(root) in instanced_nodes and not root._is_shape:
            raise NotImplementedError(f"delete of the instanced node {root.name}")
        gone += [f"{path}|" for path in root.paths]
    staying: set[int] = set()
    for root in roots:
        for node in scene._subtree(root)[1:]:
            if id(node) not in instanced_nodes or id(node) in staying:
                continue
            lost = [p for p in node.paths if f"{p}|".startswith(tuple(gone))]
            if len(lost) < len(node.paths):
                removal.leave(node, lost[0])
                staying.update(id(below) for below in scene._subtree(node))
    return staying


def remove_parent(scene: Scene, wiring: Wiring, path: str, check: bool) -> None:
    """`parent -removeObject`. A node with no other parent is deleted. With
    `check` nothing changes, only the refusals are raised."""
    node, path = wiring.names.one(path)
    if id(node) not in scene._instance_parents():
        # Also a node with several paths by an instance above it
        if check:
            _plan(scene, wiring, [(node, path)], True)
        else:
            delete(scene, wiring, (wiring.names.name(node, path),), {})
        return
    removal = _Removal(scene, wiring)
    removal.leave(node, path)
    removal.doom([])
    removal.empty(set())
    keeping = _keeping(scene, wiring, removal)
    if not check:
        _take(scene, wiring, removal, keeping)


def _keeping(
    scene: Scene, wiring: Wiring, removal: _Removal, going: Node | None = None
) -> list[tuple[Attribute, Any]]:
    """What the plugs of the nodes that stay keep, after the refusals. The
    edits of the reference node `going` go with it."""
    doomed = removal.doomed
    leaving = {id(node) for node, _ in removal.leaving}
    for record in scene._storage.instances():
        # The child may be a node of a reference, which the file lacks
        child = scene._find(record.child, primary=True)
        above = scene._find(record.parent)
        if child is None and above is not None and id(above) in doomed:
            raise NotImplementedError(f"delete of {above.name}, above {record.child}")
        if child is None or above is None or id(child) in leaving:
            continue
        if id(child) not in doomed and id(above) in doomed:
            raise NotImplementedError(f"delete of {above.name}, above an instance")
        if id(child) in doomed and child.is_referenced:
            raise NotImplementedError(f"delete of the instanced node {child.name}")
    gone_names = {node.name for node in doomed.values()}
    for holder, edits in scene._edits_mentioning(gone_names):
        if holder.node is going:
            continue
        for name in edited_nodes(edits):
            try:
                found_node = scene._find(name)
            except ValueError:
                continue
            if found_node is not None and id(found_node) in doomed:
                raise NotImplementedError(
                    f"delete of {name}, which a reference edit names"
                )
    # Read before anything goes
    removal.linked = []
    kept: list[tuple[Attribute, Any]] = []
    for source, destination in removal.cut.values():
        node = destination.node
        if id(node) in doomed or id(source.node) not in doomed:
            continue
        dropped = removal.dropped.get(id(node))
        if dropped is not None and _element(destination) in dropped[1]:
            continue
        element = node.attr(instanced(destination))
        spec = element.spec
        source_kept = removal.bypass(source)
        if source_kept is not None:
            removal.linked.append((source_kept, destination))
            continue
        value = _kept(wiring, element)
        if value is None:
            continue
        if isinstance(value, Created):
            kept.append((element, value))
            continue
        own = len(element._path)
        for level, locked in element._stated_flags()[0].items():
            if locked and (
                level != own or spec is None or spec.kind not in NUMBER_KINDS
            ):
                # The value would come after the record that locks the plug
                raise NotImplementedError(
                    f"delete of {source.node.name}, which drives the locked {element}"
                )
        kept.append((element, value))
    return kept


def _sides(
    wiring: Wiring, blend: Node, cut: Container[int]
) -> tuple[dict[str, Plug], dict[str, Plug]]:
    """What drives the two sides of a `pairBlend`, by channel, the
    connections of the places `cut` left out."""
    sides: tuple[dict[str, Plug], dict[str, Plug]] = ({}, {})
    for position, source, destination in wiring.entries(blend):
        if destination.node is not blend or position in cut:
            continue
        name = leaf_name(destination.attribute)
        if name in ("it1", "it2", "ir1", "ir2"):
            raise NotImplementedError(f"delete next to {blend.name}, fed by compounds")
        if name[:2] in ("it", "ir"):
            sides[int(name[3]) - 1][name[1:3]] = source
    return sides


def _one_sided(wiring: Wiring, removal: _Removal) -> list[Node]:
    """The `pairBlend` nodes a deletion leaves with nothing to blend, one
    side of them driven or none."""
    found: list[Node] = []
    for _, destination in removal.cut.values():
        blend = destination.node
        if blend.type != "pairBlend" or id(blend) in removal.doomed or blend in found:
            continue
        if leaf_name(destination.attribute)[:2] not in ("it", "ir"):
            continue
        if not all(_sides(wiring, blend, removal.cut)):
            found.append(blend)
    return found


def _unblend(
    scene: Scene, wiring: Wiring, blend: Node, cut: Container[int]
) -> str | None:
    """Connect what is left of each side of a `pairBlend` that goes to what
    it drives, the first side first. Returns the plug that weighs it when
    the node it drives was given it for that."""
    first, second = _sides(wiring, blend, cut)
    driven = []
    for position, source, destination in list(wiring.entries(blend)):
        if source.node is not blend:
            continue
        driven.append(destination.node)
        channel = leaf_name(source.attribute)[1:]
        giver = first.get(channel) or second.get(channel)
        if giver is not None:
            redrive(scene, wiring, position, giver)
    weight = wiring.driver(blend, "w", "weight")
    if weight is None or weight.node not in driven:
        return None
    name = root_name(weight.attribute)
    if weight.node._added(name) is None or weight.node.attr(name).locked:
        return None
    return wiring.name(weight)


def _delete_weight(scene: Scene, wiring: Wiring, plug: str) -> None:
    """Delete the attribute that weighed a blend, with its keys."""
    name, _, attribute = plug.partition(".")
    found = wiring.into(wiring.names.one(name)[0].attr(attribute))
    if found is not None and is_a(found[1].node, "animCurve"):
        delete(scene, wiring, (wiring.names.name(found[1].node),), {})
    delete_attr(scene, wiring, (plug,), {})


def beside_faces(names: Names, args: tuple[Any, ...]) -> tuple[Any, ...]:
    """The words of `delete` that name what goes with components deleted by
    the same command. Maya leaves locked nodes and those outside the DAG but
    sets, and raises nothing."""
    found = []
    for word in strings(args):
        if "." in word:
            continue
        for node, path in names.picked(word):
            if (node.is_dag or is_a(node, "objectSet")) and not node.locked:
                found.append(names.name(node, path))
    return tuple(found)


def asked(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> tuple[list[Named], list[tuple[str, str]]]:
    """The nodes `delete` is given, and the connections it cuts for
    `inputConnectionsAndNodes`."""
    names = wiring.names
    targets: list[Named] = []
    cuts: list[tuple[str, str]] = []
    for word in strings(args):
        node_name, dot, attribute = word.partition(".")
        if not dot:
            targets += _named_alone(wiring, word, flags)
            continue
        if flags.get("inputConnectionsAndNodes"):
            node, _ = names.one(node_name)
            plug = node.attr(attribute)
            if plug.locked and wiring.into(plug) is not None:
                log.warning(
                    "Skipping '%s.%s'. Connections to a locked attribute cannot be "
                    "broken.",
                    node_name,
                    plug.name,
                )
                continue
            source, gone = _input_gone(wiring, plug, word)
            if source is not None:
                cuts.append((source, word))
            if gone is not None:
                targets += names.picked(names.name(gone))
            continue
        check_there(names, word)
        if is_component(names, word):
            continue
        node, _ = owner(names, node_name, attribute)
        targets += _around(wiring, node, word, flags)
    return targets, cuts


def check_delete(wiring: Wiring, nodes: list[Node]) -> None:
    """Raise what `delete` of nodes outside the DAG refuses."""
    _plan(wiring.names.scene, wiring, [(node, node.name) for node in nodes], True)


def delete(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> None:
    handled = (
        "constructionHistory",
        "channels",
        "staticChannels",
        "timeAnimationCurves",
        "unitlessAnimationCurves",
        "inputConnectionsAndNodes",
        "constraints",
    )
    names = wiring.names
    if flags.get("all"):
        if not flags.get("constructionHistory") and not flags.get("channels"):
            raise RuntimeError(
                '"delete -all" is not supported anymore. Use "file -f -new;" instead.'
            )
        flags = {flag: value for flag, value in flags.items() if flag != "all"}
        args = tuple(names.name(node) for node in names.nodes if node.is_transform)
    check_flags("delete", flags, handled)
    if flags.get("constructionHistory"):
        _delete_history(scene, wiring, args)
        if not any(flags.get(flag) for flag in _AROUND):
            return
    targets, cuts = asked(wiring, args, flags)
    for node, _ in targets:
        if node.type == "animLayer" and layers.members(wiring, node):
            # Taking its plugs out comes first
            raise NotImplementedError(f"delete of the animation layer {node.name}")
    by_name = not flags.get("constraints")
    plan = _plan(scene, wiring, targets, by_name)
    if cuts:
        # Refused first, then the connections go, which changes the plan
        for cut in cuts:
            disconnect(scene, wiring, cut, {})
        plan = _plan(scene, wiring, targets, by_name)
    if plan is None:
        return
    if len(targets) > 1 and any(
        end.node.type in ("pairBlend", "blendWeighted")
        for _, end in plan[0].cut.values()
    ):
        # Maya deletes one after the other, and what is left of a blend
        # tells what the plugs keep
        for node, path in sorted(targets, key=lambda named: not named[0].is_dag):
            if scene._find(path) is node:
                delete(scene, wiring, (names.name(node, path),), {})
        return
    weights = []
    unblended: list[Node] = []
    while True:
        # A blend named itself goes while everything still drives it
        blends = [n for n, _ in targets if n.type == "pairBlend" and n not in unblended]
        cut: Container[int] = () if blends else plan[0].cut
        blends = blends or _one_sided(wiring, plan[0])
        if not blends:
            break
        unblended += blends
        targets += [(n, n.name) for n in blends if all(n is not m for m, _ in targets)]
        # Refused before anything changes
        _plan(scene, wiring, targets, by_name)
        for blend in blends:
            weight = _unblend(scene, wiring, blend, cut)
            if weight is not None:
                weights.append(weight)
        plan = _plan(scene, wiring, targets, by_name)
        assert plan is not None  # the same nodes go
    bypassed = False
    for node, _ in targets:
        if node.type in CONVERSIONS and id(node) in plan[0].doomed:
            # Maya connects the source of a conversion node to its
            # destinations before it deletes it, which changes what the
            # others keep
            bypassed = _bypass(wiring, node) or bypassed
    if bypassed:
        plan = _plan(scene, wiring, targets, by_name)
        assert plan is not None  # the same nodes go
    _take(scene, wiring, *plan)
    for weight in weights:
        _delete_weight(scene, wiring, weight)


def delete_reference(scene: Scene, wiring: Wiring, node: Node) -> None:
    """Remove a reference that is not loaded. Maya deletes its node, and
    what a node deleted takes along."""
    removal = _Removal(scene, wiring)
    removal.doom([node])
    removal.empty(set())
    if _one_sided(wiring, removal):
        raise NotImplementedError(f"removal of {node.name}, which drives a blend")
    # Everything is refused before anything changes
    _keeping(scene, wiring, removal, node)
    fed = []
    for position, (source, destination) in removal.cut.items():
        other = destination.node
        if other.type in CONVERSIONS and id(other) in removal.doomed:
            # It passes what the placeholder holds until it goes too
            continue
        if source.node is node and other is not node:
            element = other.attr(instanced(destination))
            dropped = removal.dropped.get(id(other))
            keep = dropped is None or _element(destination) not in dropped[1]
            if keep:
                _kept(wiring, element)
            fed.append((position, element, keep))
    for position, element, keep in fed:
        # The placeholders go first, a constraint then gives what it does
        # without them
        _unwire(scene, wiring, position, element, keep)
        del removal.cut[position]
    kept = _keeping(scene, wiring, removal, node)
    del removal.doomed[id(node)]
    for position, (source, _) in list(removal.cut.items()):
        if source.node.name == referencing.SHARED:
            # `remove` goes by it to tell the last reference
            del removal.cut[position]
    _take(scene, wiring, removal, kept)
    referencing.remove(scene, node)


def _take(
    scene: Scene,
    wiring: Wiring,
    removal: _Removal,
    kept: list[tuple[Attribute, Any]],
) -> None:
    """Take away what a deletion was found to."""
    names = wiring.names
    doomed = removal.doomed
    for node in doomed.values():
        names.keep(node.name)
    wiring.cut(sorted(removal.cut))
    for source, destination in removal.linked:
        wiring.connect(source, destination)
    for element, value in kept:
        if not _drivers(wiring, element):
            write_kept(element, value)
    for node, elements in removal.dropped.values():
        if id(node) not in doomed:
            drop_groups(node, elements)
    lost = []
    for _, destination in removal.cut.values():
        node = destination.node
        if id(node) not in doomed:
            lost.append(node.attr(instanced(destination)))
    drop_targets(scene, wiring, lost)
    # The order Maya leaves the children in, by the parent that stays
    orders: dict[int, tuple[Node, list[Node]]] = {}
    linked = []
    for node, index in removal.leaving:
        kept_parent = scene._find(parent_path(node.paths[1 - index]))
        if kept_parent is not None and id(kept_parent) not in orders:
            children = list(scene._child_nodes(kept_parent))
            orders[id(kept_parent)] = kept_parent, children
        for below in scene._subtree(node):
            for position, _, _ in wiring.entries(below):
                record = wiring.record(position)
                if record is not None:
                    linked.append((below, record))
    for node, index in removal.leaving:
        scene._drop_instance(node, scene._find(parent_path(node.paths[index])))
    for parent, order in orders.values():
        scene._order_children(parent, scene._child_nodes(parent), order)
    for below, record in linked:
        ends = _single_path(scene, below, record.source, record.destination)
        if ends != (record.source, record.destination):
            scene._rewire(record, *ends)
    if scene._instance_parents():
        scene._remove_instances(list(doomed.values()))
    scene._remove_nodes(list(doomed.values()))


def _single_path(
    scene: Scene, node: Node, source: str, destination: str
) -> tuple[str, str]:
    """The ends of a connection of a node left with one path, those that name
    the path it had besides or its element of `iog` told again."""
    ends = []
    for text in (source, destination):
        name, dot, attribute = text.partition(".")
        if last_name(name).lstrip(":") == node.name:
            found = scene._find(name)
            if found is None:
                name = scene._stored_name(node, node.path)
            if found is None or found is node:
                attribute = re.sub(r"^iog\[\d+\]", "iog", attribute)
        ends.append(f"{name}{dot}{attribute}")
    return ends[0], ends[1]


def disconnect(
    scene: Scene, wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> str:
    """`disconnectAttr`, which deletes a conversion node the connection went
    through, as Maya does."""
    args = first_of(wiring.names, two_plugs(args))
    told, middle = disconnect_attr(scene, wiring, args, flags)
    if middle is not None:
        delete(scene, wiring, (middle.name,), {})
    return told


def _bypass(wiring: Wiring, node: Node) -> bool:
    """Connect the source of a conversion node to its destinations, through
    a new node where the units differ, as Maya does before deleting it.
    Whether it connected any."""
    sources, destinations = wiring.ends(node)
    for source in sources:
        for destination in destinations:
            plugs = (wiring.name(source), wiring.name(destination))
            connect_attr(wiring.names.scene, wiring, plugs, {"force": True})
    return bool(sources and destinations)
