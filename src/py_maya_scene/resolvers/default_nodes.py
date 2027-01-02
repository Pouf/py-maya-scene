"""The default nodes Maya gives every scene, whether a file names them or not."""

from __future__ import annotations

from .file_attributes import maya_year

# The nodes every scene has that files create like any other, with their
# types. Maya refuses to delete or rename them
STARTUP_NODES = {
    "layerManager": "displayLayerManager",
    "defaultLayer": "displayLayer",
    "renderLayerManager": "renderLayerManager",
    "defaultRenderLayer": "renderLayer",
}

# In the order `ls` lists them, ahead of the nodes of the file. Measured on
# Maya 2019, 2022, 2024 and 2025
_NAMES = (
    "time1",
    "sequenceManager1",
    "hardwareRenderingGlobals",
    "renderPartition",
    "renderGlobalsList1",
    "defaultLightList1",
    "defaultShaderList1",
    "postProcessList1",
    "defaultRenderUtilityList1",
    "defaultRenderingList1",
    "lightList1",
    "defaultTextureList1",
    "lambert1",
    "particleCloud1",
    "initialShadingGroup",
    "initialParticleSE",
    "initialMaterialInfo",
    "shaderGlow1",
    "dof1",
    "defaultRenderGlobals",
    "defaultRenderQuality",
    "defaultResolution",
    "defaultLightSet",
    "defaultObjectSet",
    "defaultViewColorManager",
    "defaultColorMgtGlobals",
    "hardwareRenderGlobals",
    "characterPartition",
    "defaultHardwareRenderGlobals",
    "hyperGraphInfo",
    "hyperGraphLayout",
    "globalCacheControl",
    "strokeGlobals",
    "ikSystem",
    "dynController1",
)


def default_node_names(version: str) -> list[str]:
    """The default nodes of a scene saved by Maya `version`, in `ls` order."""
    names = list(_NAMES)
    # Maya 2019 has no `standardSurface1`, Maya 2022 to 2025 list it after
    # `lambert1`. The shader came with Maya 2020
    if maya_year(version) >= 2020:
        names.insert(names.index("lambert1") + 1, "standardSurface1")
    return names


# The connections Maya makes between its default nodes in the order
# `listConnections` tells, source then destination. Measured on Maya 2019,
# the order on Maya 2022 and 2025
_CONNECTIONS = (
    ("defaultRenderGlobals.message", "renderGlobalsList1.renderGlobals[0]"),
    ("defaultRenderQuality.message", "renderGlobalsList1.renderQualities[0]"),
    ("defaultRenderQuality.message", "defaultRenderGlobals.quality"),
    ("defaultResolution.message", "renderGlobalsList1.renderResolutions[0]"),
    ("defaultResolution.message", "defaultRenderGlobals.resolution"),
    ("dof1.message", "postProcessList1.postProcesses[1]"),
    ("lambert1.outColor", "initialShadingGroup.surfaceShader"),
    ("lambert1.outColor", "initialParticleSE.surfaceShader"),
    ("initialParticleSE.partition", "renderPartition.sets[1]"),
    ("initialShadingGroup.message", "initialMaterialInfo.shadingGroup"),
    ("initialShadingGroup.partition", "renderPartition.sets[0]"),
    ("lambert1.message", "defaultShaderList1.shaders[0]"),
    ("particleCloud1.message", "defaultShaderList1.shaders[1]"),
    ("particleCloud1.outColor", "initialParticleSE.volumeShader"),
    ("shaderGlow1.message", "postProcessList1.postProcesses[0]"),
)


def default_connections(version: str) -> list[tuple[str, str]]:
    """The connections between the default nodes of a scene saved by Maya
    `version`, which no file stores."""
    year = maya_year(version)
    connections = []
    for source, destination in _CONNECTIONS:
        if year >= 2020 and source == "particleCloud1.message":
            # `standardSurface1` takes the place after `lambert1`, measured
            # on Maya 2022 to 2025
            connections.append(("standardSurface1.message", destination))
            destination = "defaultShaderList1.shaders[2]"
        if year >= 2024 and source == "lambert1.outColor":
            # The default surface shader of Maya 2024 and 2025, still
            # `lambert1` in Maya 2022
            source = "standardSurface1.outColor"
        connections.append((source, destination))
    return connections
