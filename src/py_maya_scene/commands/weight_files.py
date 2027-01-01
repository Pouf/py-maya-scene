"""`deformerWeights`, the weights of a skin cluster in an XML file."""

from __future__ import annotations

import logging
from typing import Any
from xml.etree import ElementTree
from xml.sax.saxutils import quoteattr

from ..binary.scene_chunks import float32_or_infinity as float32
from ..models.node import Node
from .connections import Wiring
from .flags import COMMAND_ERROR, check_flags, several, strings
from .geometry import deformed_shapes, points
from .nodes import is_a
from .rig import all_weights, influences_of
from .skin_edits import original_of, store_weights
from .transforms import world_matrix

log = logging.getLogger(__name__)


def _skin(wiring: Wiring, flags: dict[str, Any]) -> Node:
    """The one skin cluster named."""
    words = [str(word) for word in several(flags.get("deformer"))]
    if not words:
        raise RuntimeError("A shape or a deformer must be given.")
    if len(words) > 1:
        raise NotImplementedError("deformerWeights of several deformers")
    found = wiring.names.find(words[0])
    if len(found) != 1 or found[0][0].type != "skinCluster":
        if len(found) == 1 and is_a(found[0][0], "geometryFilter"):
            raise NotImplementedError(f"deformerWeights of {words[0]}")
        raise RuntimeError("Unable to find valid deformer.")
    return found[0][0]


def _numbers(values: list[float]) -> str:
    return "".join(f"{value:.6f} " for value in values)


def deformer_weights(
    wiring: Wiring, args: tuple[Any, ...], flags: dict[str, Any]
) -> str:
    """Write the weights of a skin cluster to a file with `export`, or take
    them from one with `import`, by vertex number. The path of the file."""
    reading, writing = bool(flags.get("import")), bool(flags.get("export"))
    words = strings(args)
    if len(words) != 1:
        raise RuntimeError(COMMAND_ERROR)
    if not reading and not writing:
        raise RuntimeError("Either the import or the export flag must be set.")
    handled = (
        *("import", "export", "deformer", "path", "method"),
        *("weightPrecision", "weightTolerance", "defaultValue"),
    )
    check_flags("deformerWeights", flags, handled)
    if reading and writing:
        raise NotImplementedError("deformerWeights -export -import")
    skin = _skin(wiring, flags)
    folder = str(flags.get("path") or "")
    if not folder:
        # Maya takes the folder of the session's project
        raise NotImplementedError("deformerWeights with no path")
    slash = "" if folder.endswith(("/", "\\")) else "/"
    path = f"{folder}{slash}{words[0]}"
    if writing:
        if not path.endswith(".xml"):
            raise RuntimeError(COMMAND_ERROR)
        text = _written(wiring, skin, path, flags)
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as file:
                file.write(text)
        except FileNotFoundError:
            # Maya says nothing of it
            log.warning("No folder to write %s in.", path)
        return path
    if flags.get("method", "index") != "index":
        raise NotImplementedError(f"deformerWeights by {flags['method']}")
    try:
        lists = ElementTree.parse(path).getroot().findall("weights")
    except (OSError, ElementTree.ParseError):
        raise RuntimeError(f"Unable to open the specified file: '{path}'.") from None
    _read(wiring, skin, lists)
    return path


def copy_deformer_weights(args: tuple[Any, ...], flags: dict[str, Any]) -> None:
    """Refused. Maya only takes shapes, not two deformers alone."""
    if not strings(args) and flags.get("destinationShape") is None:
        raise RuntimeError(
            "A skinCluster node should be specified with the -destinationSkin/-ds flag."
        )
    raise NotImplementedError("copyDeformerWeights between shapes")


def _written(wiring: Wiring, skin: Node, path: str, flags: dict[str, Any]) -> str:
    """What the file holds, the points and the weights of each influence that
    differ from `defaultValue`."""
    shapes = deformed_shapes(wiring, skin)
    if len(shapes) != 1:
        raise NotImplementedError(f"deformerWeights of {skin.name}, of no one shape")
    ((index, shape),) = shapes
    source = wiring.driver(skin, f"orggeom[{index}]")
    original = original_of(wiring, skin) if source is None else source.node
    if shape.type not in ("mesh", "nurbsCurve") or shape.parent is None:
        raise NotImplementedError(f"deformerWeights of a {shape.type}")
    precision = flags.get("weightPrecision")
    digits = 3 if precision is None else int(precision)
    default = float(flags.get("defaultValue") or 0.0)
    tolerance = flags.get("weightTolerance")
    tolerance = 0.001 if tolerance is None else float(tolerance)
    place = world_matrix(wiring, shape.parent, shape.parent.paths[0])
    spots = points(wiring, original, single=True)
    named = quoteattr(shape.name)
    lines = [
        '<?xml version="1.0"?>\n<deformerWeight>\n',
        f'  <headerInfo fileName={quoteattr(path)} worldMatrix="{_numbers(place)}"/>\n',
        f'  <shape name={named} group="0" stride="3" size="{len(spots)}" '
        f'max="{len(spots) - 1}">\n',
    ]
    for number, spot in enumerate(spots):
        told = " ".join(f"{value:.6f}" for value in spot)
        lines.append(f'    <point index="{number}" value=" {told}"/>\n')
    lines.append("  </shape>\n")
    weights = all_weights(skin)
    vertices = sorted(weights)
    influences = influences_of(wiring, skin)
    for layer, index in enumerate(sorted(influences)):
        rows = []
        last = 0
        for vertex in vertices:
            weight = weights[vertex].get(index, 0.0)
            if abs(weight - default) > tolerance:
                rows.append(
                    f'    <point index="{vertex}" value="{weight:4.{digits}f}"/>\n'
                )
                last = vertex
        lines.append(
            f"  <weights deformer={quoteattr(skin.name)} "
            f"source={quoteattr(influences[index].name)} shape={named} "
            f'layer="{layer}" defaultValue="{default:4.{digits}f}" '
            f'size="{len(rows)}" max="{last}"'
        )
        lines += [">\n", *rows, "  </weights>\n"] if rows else ["/>\n"]
    lines.append("</deformerWeight>\n")
    return "".join(lines)


def _read(wiring: Wiring, skin: Node, lists: list[ElementTree.Element]) -> None:
    """Give every vertex the weights a file lists, or its default, for the
    influences it names, the first of those of one name. Maya normalizes
    none."""
    deformers = {entry.get("deformer") for entry in lists}
    shapes = {entry.get("shape") for entry in lists}
    if len(deformers) > 1 or len(shapes) > 1:
        raise NotImplementedError("deformerWeights from the file of several deformers")
    influences: dict[str, int] = {}
    for index, node in sorted(influences_of(wiring, skin).items()):
        influences.setdefault(node.name, index)
    stored = all_weights(skin)
    weights = {}
    for vertex in range(len(points(wiring, original_of(wiring, skin)))):
        weights[vertex] = dict(stored.get(vertex, {}))
    for entry in lists:
        source = entry.get("source", "")
        if source not in influences:
            log.warning(
                "Unable to find the match weight set name '%s' to given deformer.",
                source,
            )
            continue
        given = {}
        for listed in entry.findall("point"):
            given[int(listed.get("index", ""))] = float(listed.get("value", ""))
        default = float(entry.get("defaultValue", "0"))
        for vertex, held in weights.items():
            held[influences[source]] = float32(given.get(vertex, default))
    store_weights(skin, weights)
