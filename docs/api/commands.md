# Commands

`scene.cmds` takes the commands of `maya.cmds` below, with their arguments
and their flags by long or short name. A flag Maya has that is not listed
raises `NotImplementedError`, some only with another value than the one that
changes nothing, as the `twist` of an extrusion. A flag Maya does not have
raises `TypeError`, as in Maya. What a command refuses where Maya would not is
listed in [Known Limitations](../limitations.md#commands).

The selection starts empty, as Maya does not save it. `select`,
`createNode`, `shadingNode` and `parent` change it, and the commands Maya
gives the selection to when they are given no node take it. Names may be
patterns (`arm*`, `*.translateX`) wherever Maya takes them.

```python
cmds = scene.cmds
cmds.setAttr("box.translateX", 2)
print(cmds.listConnections("box", plugs=True))
scene.save_as("edited.ma")
```

## Queries

| Command | Flags |
|---|---|
| `ls` | `long`, `showType`, `dagObjects`, `assemblies`, `type`, `exactType`, `transforms`, `shapes`, `cameras`, `lights`, `geometry`, `sets`, `partitions`, `materials`, `textures`, `references`, `referencedNodes`, `readOnly`, `defaultNodes`, `lockedNodes`, `noIntermediate`, `intermediateObjects`, `allPaths`, `objectsOnly`, `flatten`, `uuid`, `recursive`, `shortNames`, `selection`, `orderedSelection`, `hilite`, `visible`, `dependencyNodes`, `showNamespace` |
| `objExists` | |
| `nodeType` | `inherited` |
| `objectType` | `isType`, `isAType` |
| `listRelatives` | `children`, `parent`, `allParents`, `shapes`, `allDescendents`, `fullPath`, `path`, `type`, `noIntermediate` |
| `listConnections` | `source`, `destination`, `plugs`, `connections`, `shapes`, `type`, `exactType`, `skipConversionNodes`, `fullNodeName` |
| `connectionInfo` | `isSource`, `isDestination`, `sourceFromDestination`, `destinationFromSource`, `isExactSource`, `isExactDestination`, `getExactSource`, `getExactDestination`, `isLocked`, `getLockedAncestor` |
| `isConnected` | |
| `getAttr` | `time`, `lock`, `keyable`, `channelBox`, `settable`, `type`, `asString`, `multiIndices`, `size`, `silent` |
| `keyframe` | `query` with `timeChange`, `floatChange`, `valueChange`, `keyframeCount`, `indexValue`, `breakdown`, `name`, `eval`, `time`, `float`, `index`, `absolute`, `selected`, `attribute`, `shape` |
| `keyTangent` | `query` with `inTangentType`, `outTangentType`, `ix`, `iy`, `ox`, `oy`, `inAngle`, `outAngle`, `inWeight`, `outWeight`, `lock`, `weightLock`, `weightedTangents`, `time`, `float`, `index`, `absolute`, `attribute`, and `global` with `inTangentType`, `outTangentType`, `weightedTangents` |
| `findKeyframe` | `which`, `time`, `curve`, `attribute`, `shape` |
| `setDrivenKeyframe` | `query` with `driver`, `currentDriver` or `driven` |
| `listHistory` | `future`, `breadthFirst`, `pruneDagObjects`, `levels`, `leaf`, `interestLevel`, `allFuture`, `allConnections`, `groupLevels`, `historyAttr`, `fastIteration` |
| `skinCluster` | `query` with `influence`, `weightedInfluence`, `geometry`, `maximumInfluences`, `normalizeWeights`, `dropoffRate`, `skinMethod` |
| `skinPercent` | `query` with `value`, `transform`, `ignoreBelow` |
| `percent` | `query` with `value`, of a cluster or a delta mush |
| `polyEditUV` | `query` with `uValue`, `vValue` |
| `arclen` | `constructionHistory` off |
| `convertUnit` | `fromUnit`, `toUnit` |
| `listAnimatable` | `type` |
| `mute` | `query` |
| `dagPose` | `query` with `bindPose`, `members`, `name` |
| `shot` | `query` with `startTime`, `endTime`, `sequenceStartTime`, `sequenceEndTime`, `scale`, `track`, `shotName`, `currentCamera` |
| `uvLink` | `query` with `texture` |
| `unknownPlugin` | `query` with `list`, `version`, `nodeTypes`, `dataTypes`, and `remove` |
| `unknownNode` | `query` with `plugin`, `realClassName`, `realClassTag` |
| `allNodeTypes` | |
| `colorManagementFileRules` | `evaluate`, `listRules`, and `restoreDefaults` |
| `deformerWeights` | `export` of a skin cluster with `path`, `deformer`, `weightPrecision`, `weightTolerance`, `defaultValue` |
| `cacheFile` | `query` with `fileName`, `descriptionFileName`, `channelName`, `geometry`, `cacheInfo` |
| `cacheFileCombine` | `query` with `layerNode`, `nextAvailable` |
| `polyCompare` | `vertices`, `edges`, `faceDesc`, `uvSets`, `uvSetIndices`, `colorSets`, `colorSetIndices`, `userNormals` |
| `polyHole` | `query` of `assignHole` |
| `sound` | `query` with one of `offset`, `file`, `mute`, `sourceStart`, `sourceEnd`, `endTime`, `length`, `name` |
| `parentConstraint`, `pointConstraint`, `orientConstraint`, `aimConstraint`, `scaleConstraint`, `poleVectorConstraint`, `normalConstraint`, `tangentConstraint`, `pointOnPolyConstraint` | `query` with `targetList`, `weightAliasList`, `maintainOffset`, `offset` |
| `ikHandle` | `query` with `startJoint`, `endEffector`, `solver`, `jointList`, `sticky` |
| `joint` | `query` with `position`, `absolute`, `relative`, `orientation`, `radius`, `scaleCompensate`, `degreeOfFreedom` |
| `camera` | `query` with `aspectRatio`, `horizontalFilmAperture`, `verticalFilmAperture`, `horizontalFieldOfView`, `verticalFieldOfView`, `orthographic`, `nearClipPlane`, `farClipPlane`, `centerOfInterest`, `focalLength`, `lensSqueezeRatio`, `filmFit`, `overscan`, `horizontalFilmOffset`, `verticalFilmOffset`, `cameraScale`, `lockTransform`, `orthographicWidth`, `motionBlur`, `shutterAngle`, `panZoomEnabled`, `horizontalPan`, `verticalPan`, `zoom`, `horizontalShake`, `startupCamera` |
| `listCameras` | `perspective`, `orthographic` |
| `animLayer` | `query` with `root`, `children`, `parent`, `attribute`, `blendNodes`, `affectedLayers`, `findCurveForPlug`, `mute`, `lock`, `solo`, `weight`, `override`, `passthrough`, `selected`, `preferred`, `animCurves` |
| `filePathEditor` | `query` with `listDirectories` of an empty text, `listFiles` with `withAttribute`, `attributeOnly`, `listRegisteredTypes` |
| `listSets` | `object` with `type` and `extendToShape`, `allSets` |
| `aliasAttr` | `query` of a node or a plug |
| `blendShape` | `query` with `target`, `weight`, `weightCount`, `envelope`, `geometry` |
| `transformLimits` | `query` with each axis of `translation`, `rotation`, `scale` and their `enable` flags |
| `pluginInfo` | `query` with `loaded`, `registered`, `version`, `listPlugins`, `name`, `pluginsInUse`, `autoload` |
| `about` | `query`, `version`, `majorVersion`, `batch`, `apiVersion` |
| `listAttr` | `userDefined`, `keyable`, `locked`, `unlocked`, `channelBox`, `scalar`, `hasData`, `string`, `shortNames`, `visible`, `category`, `settable`, `array`, `scalarAndArray`, `connectable`, `read`, `write`, `multi` on a plug or with `string` |
| `attributeQuery` | `node`, `enum`, `numberOfChildren`, `range`, `softRange`, `exists`, `longName`, `shortName`, `niceName`, `attributeType`, `multi`, `indexMatters`, `keyable`, `channelBox`, `hidden`, `storable`, `readable`, `writable`, `connectable`, `usedAsFilename`, `usedAsColor`, `listParent`, `listChildren`, `listEnum`, `listDefault`, `minExists`, `maxExists`, `minimum`, `maximum`, `softMinExists`, `softMaxExists`, `softMin`, `softMax`, `categories`, `type` and `typeExact` of a node type in place of `node`, `listSiblings`, `rangeExists`, `softRangeExists`, `message`, `internal`, `internalGet`, `internalSet`, `cachedInternally` |
| `referenceQuery` | `filename`, `unresolvedName`, `withoutCopyNumber`, `shortName`, `referenceNode`, `namespace`, `parent`, `child`, `isLoaded`, `nodes`, `isNodeReferenced`, `editStrings`, `editNodes`, `editAttrs`, `showDagPath`, `editCommand`, `failedEdits`, `successfulEdits`, `topReference`, `dagPath`, `parentNamespace`, `onReferenceNode`, `showNamespace`, `showFullPath` |
| `addAttr` | `query` with every flag that makes an attribute, the `has` flags of its limits (`hasMinValue`, `hasMaxValue`, `hasSoftMinValue`, `hasSoftMaxValue`), `usedAsProxy` and `exists` |
| `sets` | `query`, with `size`, `nodesOnly`, and `isMember` |
| `xform` | `query` with `worldSpace`, `objectSpace`, `matrix`, `translation`, `rotation`, `scale`, `shear`, `rotatePivot`, `scalePivot`, `pivots`, `rotateOrder`, `boundingBox`, `absolute`, `relative`, and `translation` of the components of meshes, curves, surfaces and lattices and of a pivot by name (`box.rotatePivot`) |
| `exactWorldBoundingBox` | `calculateExactly`, `ignoreInvisible` |
| `pointPosition` | `world`, `local` |
| `polyEvaluate` | `vertex`, `edge`, `face`, `uvcoord`, `triangle`, `shell`, `uvShell`, `boundingBox`, `boundingBox2d`, `boundingBoxComponent2d`, `area`, `worldArea`, `faceComponent`, `vertexComponent`, `edgeComponent`, `uvComponent`, `uvsInShell`, `uvSetName`, `accurateEvaluation` with `boundingBox`, `area` or `worldArea` |
| `polyListComponentConversion` | `fromVertex`, `fromEdge`, `fromFace`, `fromUV`, `fromVertexFace`, `toVertex`, `toEdge`, `toFace`, `toUV`, `toVertexFace`, `internal`, `border` |
| `polyInfo` | `faceToVertex`, `edgeToVertex` or `faceNormals`, or of whole meshes `nonManifoldEdges`, `nonManifoldVertices`, `laminaFaces`, `invalidEdges`, `invalidVertices` |
| `polyNormalPerVertex` | `query` with `normalXYZ`, `normalX`, `normalY`, `normalZ`, `freezeNormal` or `allLocked` |
| `polyColorSet` | `query` with `allColorSets`, `currentColorSet`, `representation` |
| `polyColorPerVertex` | `query` with `colorRGB`, `alpha` of one vertex |
| `filterExpand` | `selectionMask` 9, 12, 28, 30, 31, 32, 34, 35 or 46, `expand`, `fullPath` |
| `cluster`, `lattice`, `deformer` | `query` with `geometry`, `geometryIndices`, `envelope`, and `divisions` of a lattice |
| `polyUVSet` | `query` with `allUVSets`, `currentUVSet`, `allUVSetsIndices`, `allUVSetsWithCount` |
| `editDisplayLayerMembers` | `query`, with `fullNames` |
| `lockNode` | `query`, `lock`, `lockName`, `lockUnpublished` |
| `file` | `query` with `sceneName`, `list`, `type`, `reference`, `namespace`, `parentNamespace`, `referenceNode`, `deferReference` |
| `fileInfo` | `query` |
| `currentUnit` | `query` with `linear`, `angle`, `time`, `fullName` |
| `currentTime` | `query` |
| `autoKeyframe` | `query` of `state` |
| `namespaceInfo` | `listOnlyNamespaces`, `listNamespace` and `listOnlyDependencyNodes` with `recurse`, `currentNamespace`, `parent`, `baseName`, `shortName`, `fullName`, `isRootNamespace`, `absoluteName`, `dagPath`, `internal` |

## Edits

| Command | Flags |
|---|---|
| `setAttr` | `lock`, `keyable`, `channelBox`, `type`, `clamp`, `size`, `edit` |
| `connectAttr` | `force`, `nextAvailable`, `lock` |
| `disconnectAttr` | `nextAvailable` |
| `addAttr` | `longName`, `shortName`, `niceName`, `attributeType`, `dataType`, `enumName`, `parent`, `numberOfChildren`, `multi`, `indexMatters`, `defaultValue`, `minValue`, `maxValue`, `softMinValue`, `softMaxValue`, `keyable`, `hidden`, `storable`, `readable`, `writable`, `cachedInternally`, `internalSet`, `usedAsColor`, `usedAsFilename`, `disconnectBehaviour`, `category`, and `proxy` with `longName`, `shortName`, `keyable`, `binaryTag` |
| `addAttr` | `edit` with `minValue`, `maxValue`, `softMinValue`, `softMaxValue`, `defaultValue`, `hasMinValue`, `hasMaxValue`, `niceName`, `enumName`, `category` |
| `deleteAttr` | `attribute`, and `query` of the attributes the node has |
| `createNode` | `name`, `parent`, `shared`, `skipSelect` |
| `shadingNode` | `asShader`, `asTexture`, `asUtility`, `asLight`, `name` |
| `sets` | `name`, `empty`, `renderable`, `noSurfaceShader`, `addElement`, `include`, `remove`, `forceElement`, `clear`, `edit` |
| `select` | `add`, `deselect`, `toggle`, `clear`, `replace`, `hierarchy`, `noExpand`, `allDagObjects`, `all`, `symmetry` |
| `delete` | |
| `parent` | `relative`, `absolute`, `world`, `shape`, `noInvScale`, `noConnections`, `addObject`, `removeObject` |
| `rename` | `ignoreShape` |
| `xform` | `worldSpace`, `objectSpace`, `absolute`, `relative`, `matrix`, `translation`, `rotation`, `scale`, `shear`, `rotatePivot`, `scalePivot`, `pivots`, `zeroTransformPivots`, `centerPivots`, `centerPivotsOnComponents`, `rotateOrder`, `preserve`, `worldSpaceDistance` |
| `move` | `relative`, `absolute`, `worldSpace`, `objectSpace`, `worldSpaceDistance`, `rotatePivotRelative`, `preserveChildPosition`, `moveX`, `moveY`, `moveZ`. Of a pivot by name (`box.rotatePivot`), `relative`, `absolute`, `worldSpace`. Of the points of a mesh, a curve or a surface, `relative`, `absolute`, `worldSpace`, `objectSpace`, `localSpace` |
| `rotate` | `relative`, `absolute`, `objectSpace`, `worldSpace`, `forceOrderXYZ`, `pivot`, `preserveChildPosition`, `rotateX`, `rotateY`, `rotateZ`, `rotateXYZ`. Of the points of a mesh, a curve or a surface, `relative`, `absolute`, `objectSpace`, `worldSpace`, `pivot` |
| `scale` | `relative`, `absolute`, `objectSpace`, `worldSpace`, `pivot`, `preserveChildPosition`, `scaleX`, `scaleY`, `scaleZ`. Of the points of a mesh, a curve or a surface, `relative`, `absolute`, `objectSpace`, `worldSpace`, `pivot` |
| `group` | `empty`, `name`, `parent`, `world`, `relative`, `absolute` |
| `setKeyframe` | `attribute`, `time`, `float`, `value`, `inTangentType`, `outTangentType`, `insert`, `breakdown`, `controlPoints`, `shape` |
| `keyframe` | `edit`, `time`, `float`, `index`, `timeChange`, `valueChange`, `absolute`, `relative`, `breakdown`, `attribute`, `animation`, `option` `over`, `shape` |
| `cutKey` | `time`, `float`, `index`, `attribute`, `animation`, `selected`, `clear`, `option` `keys` or `curve`, `shape` |
| `selectKey` | `time`, `float`, `index`, `attribute`, `addTo`, `toggle`, `remove`, `replace`, `clear`, `keyframe`, `shape` |
| `copyKey` | `time`, `float`, `index`, `attribute`, `animation`, `selected`, `option` `keys` or `curve`, `controlPoints`, `shape`, `hierarchy` none |
| `pasteKey` | `time`, `attribute`, `option` `insert`, `replace`, `replaceCompletely` or `merge`, `timeOffset`, `valueOffset`, `copies`, `connect` |
| `filterCurve` | `filter` euler or simplify, `startTime`, `endTime`, `tolerance`, `timeTolerance`, `minTimeStep`, `maxTimeStep` |
| `snapKey` | `timeMultiple`, `valueMultiple`, `time`, `float`, `index`, `attribute`, `shape` |
| `keyTangent` | `edit` with `time`, `float`, `index`, `inTangentType`, `outTangentType`, `inAngle`, `outAngle`, `inWeight`, `outWeight`, `absolute`, `lock`, `weightLock`, `weightedTangents`, `attribute`, `animation`, `selected`, `stepAttributes`, and `global` with `inTangentType` and `outTangentType`, `shape` |
| `setDrivenKeyframe` | `currentDriver` or `driver`, `driverValue`, `value`, `inTangentType`, `outTangentType`, `attribute` |
| `setInfinity` | `preInfinite`, `postInfinite`, `query`, `attribute`, `shape` |
| `currentTime` | a time, `edit`, `update` |
| `namespace` | `addNamespace` with `parent`, `setNamespace`, `exists`, `rename`, `moveNamespace` with `force`, `removeNamespace` with `mergeNamespaceWithRoot`, `mergeNamespaceWithParent`, `mergeNamespaceWithOther`, `deleteNamespaceContent`, `collapseAncestors`, `validateName`, `isRootNamespace`, `absoluteName` and `recurse` with those that take them, `relativeNames` off and its `query` |
| `animLayer` | a name, or `edit` of a layer, with `parent` for a new one, `attribute`, `addSelectedObjects`, `removeAttribute`, `mute`, `lock`, `solo`, `weight`, `override`, `passthrough`, `selected`, `preferred` |
| `filePathEditor` | `replaceString` of the plugs named, `refresh` |
| `duplicate` | `name`, `returnRootsOnly`, `renameChildren`, `parentOnly`, `inputConnections`, `upstreamNodes` |
| `instance` | `name` |
| `expression` | `string`, `object`, `name`, `unitConversion`, `shortNames`, and `query` with `string`, `object` |
| `reorder` | `front`, `back`, `relative` |
| `curve` | `degree`, `point`, `knot`, `periodic`, `name` |
| `joint` | `name`, `position`, `absolute`, `relative`, `component`, `radius`, `orientation`, `rotationOrder`, `scale`, `scaleOrientation`, `scaleCompensate`, `degreeOfFreedom`, each axis of `angle`, `limit`, `limitSwitch` and `stiffness` (`angleX`), and `edit` with all of those, `setPreferredAngles`, `assumePreferredAngles`, `orientJoint` xyz, `secondaryAxisOrient` y or z up or down, `zeroScaleOrient`, `children` |
| `bakeResults` | `attribute`, `time`, `sampleBy`, `simulation`, `preserveOutsideKeys`, `sparseAnimCurveBake`, `disableImplicitControl`, `shape`, `minimizeRotation`, `removeBakedAttributeFromLayer`, `removeBakedAnimFromLayer`, and `bakeOnOverrideLayer`, `controlPoints`, `smart` off, `oversamplingRate`, `animation` objects |
| `renameAttr` | an attribute the file adds |
| `makeIdentity` | `apply`, `translate`, `rotate`, `scale`, `jointOrient`, `preserveNormals`, `normal` 0 to 3 |
| `delete` | `constructionHistory` of shapes whose history this library computes, `channels`, `staticChannels`, `inputConnectionsAndNodes`, `constraints`, `timeAnimationCurves`, `unitlessAnimationCurves` |
| `warning`, `error` | `noContext`, `showLineNumber` |
| `refresh` | `force`, `currentView`, `suspend` |
| `dgdirty` | `allPlugs`, `propagation` |
| `help` | `popupMode`, `popupDelay`, `popupDisplayTime` and their `query` |
| `evaluationManager` | `mode` `off`, and `query` of `mode` and `enabled` |
| `cycleCheck` | `evaluation` and its `query` |
| `reference` | `isNodeReferenced` |
| `file` | `reference` with `namespace`, `defaultNamespace`, `renamingPrefix`, `mergeNamespacesOnClash`, `deferReference`, `referenceNode`, `groupReference`, `groupName`, `returnNewNodes`, `loadReferenceDepth`, `type`, `options`; `loadReference` with `loadReferenceDepth`, `returnNewNodes`; `unloadReference`; `removeReference` and `importReference` with `referenceNode`; `cleanReference`; `import` with `type`, `namespace`, `defaultNamespace`, `usingNamespaces`, `mergeNamespacesOnClash`, `renamingPrefix`, `renameAll`, `preserveReferences`, `loadNoReferences`, `loadReferenceDepth`, `groupReference`, `groupName`, `returnNewNodes`, `options`; `edit` with `namespace`; `exportSelected`, `exportSelectedStrict` and `exportAll` with `type`, `force`, `preserveReferences`, `constructionHistory`, `channels`, `constraints`, `expressions`, `shader`, `options` |
| `referenceEdit` | `removeEdits` with `successfulEdits`, `failedEdits`, `editCommand`, `onReferenceNode` |
| `pickWalk` | `direction` |
| `objectCenter` | `gl`, `global`, `local`, `x`, `y`, `z` |
| `scaleKey` | `time`, `float`, `index`, `attribute`, `animation`, `selected`, `newStartTime` with `newEndTime`, `newStartFloat` with `newEndFloat`, `valueScale`, `valuePivot`, `timeScale`, `timePivot`, `floatScale`, `floatPivot`, `includeUpperBound`, `shape` |
| `directionalLight`, `ambientLight`, `pointLight`, `spotLight` | `name`, `intensity`, `rgb`, `ambientShade`, `coneAngle`, and `query` or `edit` of those values |
| `displayPref` | `materialLoadingMode` and its `query` |
| `upAxis` | `axis` and its `query`, `rotateView` |
| `selectMode` | `object`, `component` and their `query` |
| `selectPref` | `trackSelectionOrder`, `selectTypeChangeAffectsActive` and their `query` |
| `internalVar` | `userTmpDir` |
| `hilite` | `replace`, `toggle`, `unHilite` |
| `editRenderLayerGlobals` | `currentRenderLayer` the default layer, and its `query` |
| `colorManagementPrefs` | `query` of `cmEnabled`, `cmConfigFileEnabled`, `configFilePath`, `viewTransformName`, `renderingSpaceName`, `outputTransformEnabled`, `outputTransformName`, `displayName`, `viewName`, `outputUseViewTransform`, `edit` of `cmEnabled` and `outputTransformEnabled`, those of the output with `outputTarget` too |
| `displaySmoothness` | `polygonObject` and its `query`, `divisionsU`, `divisionsV`, `pointsWire`, `pointsShaded`, which meshes ignore |
| `undo` | refused |
| `redo`, `flushUndo` | nothing to redo or flush |
| `loadPlugin` | `quiet`, `name` |
| `pluginInfo` | `edit` with `autoload`, `remove` |
| `autoKeyframe` | `state` |
| `evalDeferred` | a callable, `lowestPriority`, `lowPriority` |
| `undoInfo` | `openChunk`, `closeChunk`, `chunkName`, and `query` of `state`, `stateWithoutFlush`, `redoQueueEmpty`, `undoQueueEmpty`, `undoName`, `redoName` |
| `optionVar` | `intValue`, `floatValue`, `stringValue`, `intValueAppend`, `floatValueAppend`, `stringValueAppend`, `query`, `exists`, `remove`, `clearArray`, `list` |
| `playbackOptions` | `edit`, `minTime`, `maxTime`, `animationStartTime`, `animationEndTime`, `by`, `loop`, `maxPlaybackSpeed`, `playbackSpeed`, `view`, and `query` of those |
| `spaceLocator` | `name`, `position` |
| `hide` | `allObjects` |
| `showHidden` | `allObjects`, `above` |
| `createDisplayLayer` | `name`, `empty`, `number`, `noRecurse` |
| `editDisplayLayerMembers` | `noRecurse` |
| `lockNode` | `lock`, `lockName` |
| `fileInfo` | `remove` |
| `removeMultiInstance` | `break` |
| `transformLimits` | `translationX`, `translationY`, `translationZ`, `rotationX`, `rotationY`, `rotationZ`, `scaleX`, `scaleY`, `scaleZ`, `enableTranslationX`, `enableTranslationY`, `enableTranslationZ`, `enableRotationX`, `enableRotationY`, `enableRotationZ`, `enableScaleX`, `enableScaleY`, `enableScaleZ` |
| `skinPercent` | `transformValue`, `relative`, `zeroRemainingInfluences`, `normalize`, `pruneWeights` |
| `skinCluster` | `edit` with `addInfluence`, `removeInfluence`, `weight` 0, `lockWeights`, `forceNormalizeWeights`, `influence` with `dropoffRate`, `obeyMaxInfluences`, `unbind`, `unbindKeepHistory`, `recacheBindMatrices`, `selectInfluenceVerts`, `addToSelection`, and a mesh with no history bound to joints with `toSelectedBones`, `name`, `maximumInfluences`, `dropoffRate`, `bindMethod` 0 or 1, `normalizeWeights` 1, `obeyMaxInfluences`, `weightDistribution` 0, `removeUnusedInfluence` off, `skinMethod`, `ignoreBindPose` |
| `blendShape` | a mesh with `name`, `origin`, `topologyCheck`, `frontOfChain`, `after`, `parallel`, `automatic`, `inBetween`, and `edit` with `geometry`, `remove`, `resetTargetDelta`, `weight`, `target`, `inBetween` and `inBetweenType` for one between, `tangentSpace`, and `flipTarget` with `symmetryAxis`, `symmetrySpace` |
| `sculptTarget` | `edit` with `target`, `regenerate`, `inbetweenWeight` |
| `cluster` | meshes, curves, surfaces and lattices, some of their points, or nothing, with `name`, `relative`, `envelope`, `ignoreSelected`, `weightedNode`, and `edit` with `geometry`, `envelope` |
| `percent` | a cluster or a delta mush and vertices, with `value`, `addPercent`, `multiplyPercent` |
| `lattice` | a mesh, a curve, a surface, some of its points, or nothing, with `name`, `divisions`, `ldivisions`, `objectCentered`, `outsideLattice`, `ignoreSelected`, `scale`, `rotation` |
| `reorderDeformers` | two deformers of one mesh's chain and the mesh |
| `deltaMush` | shapes, their points or what is above them, with `name`, `smoothingIterations`, `smoothingStep`, `pinBorderVertices` |
| `tension` | as `deltaMush` |
| `softMod` | `name`, `envelope`, `falloffRadius`, `falloffCenter`, `falloffMode`, `falloffAroundSelection`, `falloffMasking`, `relative`, `split`, and `query` with `geometry`, `geometryIndices` and the settings |
| `nonLinear` | `type`, `name`, `defaultScale`, `frontOfChain`, the settings of the type (`curvature`, `lowBound`), and `edit` with those |
| `wire` | `wire`, `name`, `dropoffDistance`, `crossingEffect`, `localInfluence`, `envelope`, `groupWithBase` off, `wireCount`, and `edit` or `query` with some of them |
| `deformerWeights` | `import` of a skin cluster with `path`, `deformer`, `method` index |
| `copyDeformerWeights` | `sourceDeformer`, `destinationDeformer`, `sourceShape`, `destinationShape`, `mirrorMode`, `mirrorInverse`, `noMirror`, `surfaceAssociation` |
| `gravity` | `name`, `position`, `magnitude`, `attenuation`, `directionX`, `directionY`, `directionZ` |
| `deformer` | `type` deltaMush on what `deltaMush` takes, with `name` `ignoreSelected` and the flags of `deltaMush`, and `edit` with `geometry` and `remove`, `query` with `geometry` and `geometryIndices` |
| `copySkinWeights` | `sourceSkin` and `destinationSkin` or two meshes, `noMirror`, or one skin with `mirrorMode` and `mirrorInverse`, `surfaceAssociation` closestPoint or closestComponent, `influenceAssociation`, `normalize`, `uvSpace` |
| `polyColorPerVertex` | `colorRGB`, `alpha`, `remove`, `notUndoable`, on a mesh with no history or some of its vertices |
| `polyPlane` | `name`, `width`, `height`, `subdivisionsX`, `subdivisionsY`, `subdivisionsWidth`, `subdivisionsHeight`, `axis`, `createUVs` 1 or 2, `constructionHistory` |
| `polyCube` | `name`, `width`, `height`, `depth`, `subdivisionsX`, `subdivisionsY`, `subdivisionsZ`, `subdivisionsWidth`, `subdivisionsHeight`, `subdivisionsDepth`, `axis`, `createUVs` 0 to 4, `constructionHistory` |
| `polyCylinder`, `polyCone` | `name`, `radius`, `height`, `axis`, `subdivisionsX` or `subdivisionsAxis`, `subdivisionsY` or `subdivisionsHeight`, `subdivisionsZ`, `subdivisionsCaps`, `roundCap` off, `createUVs`, `constructionHistory` |
| `nurbsPlane`, `cylinder` | `name`, `axis`, `pivot`, `degree`, `constructionHistory`, `width`, `lengthRatio`, `patchesU`, `patchesV` of a plane, `radius`, `heightRatio`, `sections`, `spans` of a cylinder |
| `polySphere` | `name`, `radius`, `subdivisionsX`, `subdivisionsY`, `subdivisionsAxis`, `subdivisionsHeight`, `axis`, `createUVs` 0 to 2, `constructionHistory` |
| `circle` | `name`, `radius`, `normal`, `normalX`, `normalY`, `normalZ`, `center`, `centerX`, `centerY`, `centerZ`, `sections`, `degree` 1 or 3, `constructionHistory` |
| `ikHandle` | `startJoint`, `endEffector`, `name`, `solver` `ikRPsolver` or `ikSCsolver`, `sticky`, `priority`, `weight`, `positionWeight`, `setupForRPsolver`, `snapHandleToEffector`, and `edit` with those values, `name`, `enableHandles`, `disableHandles` |
| `polyColorSet` | `create`, `delete`, `rename`, `copy`, `currentColorSet`, `colorSet`, `newColorSet`, `representation`, on a mesh with no history |
| `polyUVSet` | `create`, `delete`, `rename`, `copy`, `currentUVSet`, `uvSet`, `newUVSet`, on a mesh with no history |
| `polyUnite` | `name`, `mergeUVSets`, `centerPivot`, with `constructionHistory` off, as the ones below |
| `polySeparate` | `name` |
| `polyDelFacet` | faces, which `delete` takes too |
| `polyMergeVertex` | `distance`, `alwaysMergeTwoVertices`, `texture`, `mergeUVs` |
| `polyMergeUV` | `distance`, `uvSetName` |
| `polyNormal` | `normalMode` 0 |
| `polySoftEdge` | `angle` |
| `polyNormalPerVertex` | `unFreezeNormal` |
| `polyTriangulate` | triangles and quads |
| `polyCreateFacet` | `point`, `name`, `texture` |
| `polyExtrudeFacet` | `localTranslateZ`, `divisions`, `keepFacesTogether`, `smoothingAngle` |
| `polyExtrudeEdge` | the same, `offset` |
| `polySmooth` | `divisions`, `smoothUVs`, on a whole mesh |
| `polyToCurve` | `form`, `degree` 1 or 3, `name`, `conformToSmoothMeshPreview` |
| `polySelect` | `edgeLoop`, `edgeRing`, `edgeBorder`, `edgeLoopOrBorder`, `edgeLoopPath`, `edgeRingPath`, `edgeBorderPath`, `shortestEdgePath`, `extendToShell`, `asSelectString`, `noSelection`, `add`, `deselect`, `replace`, `toggle`, and `query` |
| `polySelectSp` | `loop`, `ring`, and `query` |
| `polySelectConstraint` | `mode` 0 or 3, `type`, `where`, `size`, `order`, `orderbound`, `length`, `lengthbound`, `disable` |
| `polyEditUV` | `uValue`, `vValue`, `angle`, `scaleU`, `scaleV`, `pivotU`, `pivotV`, `relative`, `uvSetName`, on a mesh with no history |
| `polyMoveVertex` | `localTranslateZ`, or `scale`, `scaleX`, `scaleY`, `scaleZ`, with `constructionHistory` off |
| `polyPlanarProjection` | `mapDirection` x, y or z, `projectionCenter`, `projectionScale`, `imageCenter`, `imageScale`, with `constructionHistory` off |
| `polyProjection` | `type` Planar, `mapDirection`, `insertBeforeDeformers`, `keepImageRatio`, with `constructionHistory` off |
| `polyForceUV` | `unitize` |
| `polyHole` | `assignHole` |
| `polyTransfer` | `uvSets` with `alternateObject` |
| `transferAttributes` | `transferPositions`, `transferUVs`, `transferNormals`, `transferColors`, `sampleSpace`, `sourceUvSpace`, `targetUvSpace`, `sourceUvSet`, `targetUvSet`, `sourceColorSet`, `targetColorSet`, `searchMethod`, `flipUVs`, `colorBorders`, `name` |
| `bakePartialHistory` | `prePostDeformers`, `preDeformers` |
| `reverseCurve`, `closeCurve` | `replaceOriginal`, `constructionHistory`, and `preserveShape` off to close a curve |
| `reverseSurface` | `direction`, `replaceOriginal`, `constructionHistory` |
| `attachCurve` | `name`, `replaceOriginal`, `method` 0, `keepMultipleKnots`, with `constructionHistory` off, as the ones below |
| `rebuildCurve` | `name`, `replaceOriginal`, `degree`, `spans`, `keepRange`, `fitRebuild`, `keepControlPoints` |
| `rebuildSurface` | `name`, `replaceOriginal`, `degreeU`, `degreeV`, `spansU`, `spansV`, `direction`, `keepRange`, `keepCorners`, `keepControlPoints` |
| `fitBspline` | `name`, `tolerance` |
| `loft` | `name`, `degree`, `uniform`, `close`, `sectionSpans`, `autoReverse`, `reverseSurfaceNormals` |
| `duplicateCurve` | an isoparm (`plane.u[0.5]`) or a curve, `name` |
| `pointOnSurface` | `parameterU`, `parameterV`, `turnOnPercentage`, and one of `position`, `normal`, `normalizedNormal`, `tangentU`, `tangentV`, `normalizedTangentU`, `normalizedTangentV` |
| `sound` | `file`, `offset`, `name`, and `edit` with those, `sourceStart`, `sourceEnd`, `endTime`, `mute` |
| `aliasAttr` | an alias and a plug, `remove` |
| `matchTransform` | `position`, `rotation`, `scale`, `pivots`, `rotatePivot`, `scalePivot`, and some axes of the first three (`positionX`, `rotationY`) |
| `unloadPlugin` | `force` |
| `parentConstraint`, `pointConstraint`, `orientConstraint`, `aimConstraint`, `scaleConstraint`, `poleVectorConstraint` | `name`, `weight`, `maintainOffset`, `offset`, `skip`, `skipTranslate`, `skipRotate`, and `edit` with `weight`, `remove`, or `offset` of a point or an orient constraint. The selection with no node named |
| `normalConstraint`, `tangentConstraint`, `pointOnPolyConstraint` | `name`, `weight`, and `edit` with `weight`, `remove`. `maintainOffset`, `offset` and `skip` of `pointOnPolyConstraint` |
| `aimConstraint`, `normalConstraint`, `tangentConstraint` | also `aimVector`, `upVector`, `worldUpVector`, `worldUpType`, `worldUpObject` |
| `camera` | `name`, `edit`, `filmFit`, `overscan`, `horizontalFilmOffset`, `verticalFilmOffset`, `lockTransform`, `cameraScale`, `focalLength`, `horizontalFilmAperture`, `verticalFilmAperture`, `nearClipPlane`, `farClipPlane`, `orthographic`, `orthographicWidth`, `centerOfInterest`, `lensSqueezeRatio`, `motionBlur`, `shutterAngle`, `panZoomEnabled`, `horizontalPan`, `verticalPan`, `zoom`, `horizontalShake`, `verticalShake`, `filmTranslateH`, `filmTranslateV`, `filmRollValue`, `displayFilmGate`, `displayResolution`, `displayGateMask`, `displaySafeAction` |
| `imagePlane` | `name`, `camera`, `fileName`, `width`, `height`, `lookThrough`, `showInAllViews` |
| `shot` | `shotName`, `startTime`, `endTime`, `sequenceStartTime`, `sequenceEndTime`, `scale`, `track`, `currentCamera`, `linkAudio`, `unlinkAudio`, and `edit` with those |
| `scriptNode` | `name`, `beforeScript`, `afterScript`, `scriptType`, `sourceType`, `ignoreReferenceEdits`, and `edit` or `query` with those |
| `createRenderLayer` | `name`, `empty`, `global`, `makeCurrent`, `noRecurse`, `number` |
| `dagPose` | `save` with `name`, `bindPose`, `selection` |
| `uvLink` | `make` with `uvSet`, `texture` |
| `cacheFile` | `createCacheNode` or `attachFile` with `fileName`, `directory`, `channelName`, `inAttr` |
| `cacheFileCombine` | shapes or a node, and `edit` with `connectCache` |
| `polyOptions` | `colorShadedDisplay`, `colorMaterialChannel`, `materialBlend`, and their `query` |
| `toggle` | `template`, `localAxis`, `controlVertex`, `editPoint`, `hull`, `state`, and `query` |
| `jointDisplayScale` | a number, `absolute`, and `query` |
| `makePaintable` | `attrType`, `uiName`, `shapeMode`, `altAttribute`, `activate`, `activateAll`, `remove`, `clearAll`, and `query` |
| `dgeval` | `verbose` |
| `CenterPivot`, `DeleteHistory`, `CreateCluster` | the commands of Maya's menus, on the nodes selected |

## Reference

::: py_maya_scene.commands.Commands
    options:
      heading_level: 3
