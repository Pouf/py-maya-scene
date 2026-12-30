# Commands

`scene.cmds` takes the commands of `maya.cmds` below, with their arguments
and their flags by long or short name. A flag Maya has that is not listed
raises `NotImplementedError`, and a flag Maya does not have raises
`TypeError`, as in Maya. What a command refuses where Maya would not is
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
| `listConnections` | `source`, `destination`, `plugs`, `connections`, `shapes`, `type`, `exactType`, `skipConversionNodes` |
| `connectionInfo` | `isSource`, `isDestination`, `sourceFromDestination`, `destinationFromSource` |
| `isConnected` | |
| `getAttr` | `time`, `lock`, `keyable`, `channelBox`, `settable`, `type`, `asString`, `multiIndices`, `size`, `silent` |
| `keyframe` | `query` with `timeChange`, `floatChange`, `valueChange`, `keyframeCount`, `indexValue`, `breakdown`, `name`, `eval`, `time`, `float`, `index`, `absolute`, `selected`, `attribute` |
| `keyTangent` | `query` with `inTangentType`, `outTangentType`, `ix`, `iy`, `ox`, `oy`, `inAngle`, `outAngle`, `inWeight`, `outWeight`, `lock`, `weightLock`, `weightedTangents`, `time`, `float`, `index`, `absolute`, `attribute`, and `global` with `inTangentType`, `outTangentType`, `weightedTangents` |
| `findKeyframe` | `which`, `time`, `curve`, `attribute` |
| `listHistory` | `future`, `breadthFirst`, `pruneDagObjects`, `levels`, `leaf`, `interestLevel`, `allFuture`, `allConnections`, `groupLevels`, `historyAttr`, `fastIteration` |
| `skinCluster` | `query` with `influence`, `weightedInfluence`, `geometry`, `maximumInfluences`, `normalizeWeights`, `dropoffRate`, `skinMethod` |
| `skinPercent` | `query` with `value`, `transform` |
| `percent` | `query` with `value`, of a cluster or a delta mush |
| `polyEditUV` | `query` with `uValue`, `vValue` |
| `arclen` | |
| `convertUnit` | `fromUnit`, `toUnit` |
| `sound` | `query` with one of `offset`, `file`, `mute`, `sourceStart`, `sourceEnd`, `endTime`, `length`, `name` |
| `parentConstraint`, `pointConstraint`, `orientConstraint`, `aimConstraint`, `scaleConstraint`, `poleVectorConstraint` | `query` with `targetList`, `weightAliasList`, `maintainOffset`, `offset` |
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
| `pluginInfo` | `query` with `loaded`, `registered`, `version`, `listPlugins`, `name` |
| `about` | `query`, `version`, `majorVersion`, `batch` |
| `listAttr` | `userDefined`, `keyable`, `locked`, `unlocked`, `channelBox`, `scalar`, `hasData`, `string`, `shortNames`, `visible`, `category`, `settable`, `multi` on a plug or with `string` |
| `attributeQuery` | `node`, `enum`, `numberOfChildren`, `range`, `softRange`, `exists`, `longName`, `shortName`, `niceName`, `attributeType`, `multi`, `indexMatters`, `keyable`, `channelBox`, `hidden`, `storable`, `readable`, `writable`, `connectable`, `usedAsFilename`, `usedAsColor`, `listParent`, `listChildren`, `listEnum`, `listDefault`, `minExists`, `maxExists`, `minimum`, `maximum`, `softMinExists`, `softMaxExists`, `softMin`, `softMax`, `categories` |
| `referenceQuery` | `filename`, `unresolvedName`, `withoutCopyNumber`, `shortName`, `referenceNode`, `namespace`, `parent`, `child`, `isLoaded`, `nodes`, `isNodeReferenced`, `editStrings`, `editNodes`, `editAttrs`, `showDagPath`, `editCommand`, `failedEdits`, `successfulEdits`, `topReference`, `dagPath`, `parentNamespace` |
| `addAttr` | `query` with every flag that makes an attribute, the `has` flags of its limits (`hasMinValue`, `hasMaxValue`, `hasSoftMinValue`, `hasSoftMaxValue`), `usedAsProxy` and `exists` |
| `sets` | `query`, with `size`, `nodesOnly`, and `isMember` |
| `xform` | `query` with `worldSpace`, `objectSpace`, `matrix`, `translation`, `rotation`, `scale`, `shear`, `rotatePivot`, `scalePivot`, `pivots`, `rotateOrder`, `boundingBox`, `absolute`, `relative`, and `translation` of the components of meshes, curves, surfaces and lattices and of a pivot by name (`box.rotatePivot`) |
| `exactWorldBoundingBox` | `calculateExactly`, `ignoreInvisible` |
| `pointPosition` | `world`, `local` |
| `polyEvaluate` | `vertex`, `edge`, `face`, `uvcoord`, `triangle`, `shell`, `uvShell`, `boundingBox`, `boundingBox2d`, `boundingBoxComponent2d`, `area`, `worldArea`, `faceComponent`, `vertexComponent`, `edgeComponent`, `uvComponent`, `uvsInShell`, `uvSetName`, `accurateEvaluation` with `boundingBox`, `area` or `worldArea` |
| `polyListComponentConversion` | `fromVertex`, `fromEdge`, `fromFace`, `fromUV`, `fromVertexFace`, `toVertex`, `toEdge`, `toFace`, `toUV`, `toVertexFace`, `internal`, `border` |
| `polyInfo` | `faceToVertex` or `edgeToVertex` |
| `polyNormalPerVertex` | `query` with `normalXYZ`, `normalX`, `normalY`, `normalZ`, `freezeNormal` or `allLocked` |
| `polyColorSet` | `query` with `allColorSets`, `currentColorSet`, `representation` |
| `polyColorPerVertex` | `query` with `colorRGB`, `alpha` of one vertex |
| `filterExpand` | `selectionMask` 9, 12, 28, 30, 31, 32, 34, 35 or 46, `expand`, `fullPath` |
| `deformer` | `query` with `geometry` |
| `polyUVSet` | `query` with `allUVSets`, `currentUVSet`, `allUVSetsIndices` |
| `editDisplayLayerMembers` | `query`, with `fullNames` |
| `lockNode` | `query`, `lock`, `lockName`, `lockUnpublished` |
| `file` | `query` with `sceneName`, `list`, `type`, `reference`, `namespace`, `parentNamespace`, `referenceNode`, `deferReference` |
| `fileInfo` | `query` |
| `currentUnit` | `query` with `linear`, `angle`, `time`, `fullName` |
| `currentTime` | `query` |
| `autoKeyframe` | `query` of `state` |
| `namespaceInfo` | `listOnlyNamespaces`, `listNamespace` and `listOnlyDependencyNodes` with `recurse`, `currentNamespace`, `parent`, `baseName`, `shortName`, `fullName`, `isRootNamespace`, `absoluteName`, `dagPath` |

## Edits

| Command | Flags |
|---|---|
| `setAttr` | `lock`, `keyable`, `channelBox`, `type`, `clamp`, `size`, `edit` |
| `connectAttr` | `force`, `nextAvailable`, `lock` |
| `disconnectAttr` | `nextAvailable` |
| `addAttr` | `longName`, `shortName`, `niceName`, `attributeType`, `dataType`, `enumName`, `parent`, `numberOfChildren`, `multi`, `indexMatters`, `defaultValue`, `minValue`, `maxValue`, `softMinValue`, `softMaxValue`, `keyable`, `hidden`, `storable`, `readable`, `writable`, `cachedInternally`, `internalSet`, `usedAsColor`, `usedAsFilename`, `disconnectBehaviour`, `category`, and `proxy` with `longName`, `shortName`, `keyable` |
| `addAttr` | `edit` with `minValue`, `maxValue`, `softMinValue`, `softMaxValue`, `defaultValue`, `hasMinValue`, `hasMaxValue`, `niceName`, `enumName`, `category` |
| `deleteAttr` | `attribute` |
| `createNode` | `name`, `parent`, `shared`, `skipSelect` |
| `shadingNode` | `asShader`, `asTexture`, `asUtility`, `asLight`, `name` |
| `sets` | `name`, `empty`, `renderable`, `noSurfaceShader`, `addElement`, `include`, `remove`, `forceElement`, `clear`, `edit` |
| `select` | `add`, `deselect`, `toggle`, `clear`, `replace`, `hierarchy`, `noExpand`, `allDagObjects`, `all` |
| `delete` | |
| `parent` | `relative`, `absolute`, `world`, `shape`, `noInvScale`, `addObject`, `removeObject` |
| `rename` | `ignoreShape` |
| `xform` | `worldSpace`, `objectSpace`, `absolute`, `relative`, `matrix`, `translation`, `rotation`, `scale`, `shear`, `rotatePivot`, `scalePivot`, `pivots`, `zeroTransformPivots`, `centerPivots`, `centerPivotsOnComponents`, `rotateOrder`, `preserve` |
| `move` | `relative`, `absolute`, `worldSpace`, `objectSpace`, `worldSpaceDistance`, `rotatePivotRelative`, `preserveChildPosition`, `moveX`, `moveY`, `moveZ`. Of a pivot by name (`box.rotatePivot`), `relative`, `absolute`, `worldSpace`. Of the points of a mesh, a curve or a surface, `relative`, `absolute`, `worldSpace`, `objectSpace`, `localSpace` |
| `rotate` | `relative`, `absolute`, `objectSpace`, `worldSpace`, `forceOrderXYZ`, `pivot`, `preserveChildPosition`, `rotateX`, `rotateY`, `rotateZ`, `rotateXYZ`. Of the points of a mesh, a curve or a surface, `relative`, `absolute`, `objectSpace`, `worldSpace`, `pivot` |
| `scale` | `relative`, `absolute`, `objectSpace`, `worldSpace`, `pivot`, `preserveChildPosition`, `scaleX`, `scaleY`, `scaleZ`. Of the points of a mesh, a curve or a surface, `relative`, `absolute`, `objectSpace`, `worldSpace`, `pivot` |
| `group` | `empty`, `name`, `parent`, `world`, `relative`, `absolute` |
| `setKeyframe` | `attribute`, `time`, `float`, `value`, `inTangentType`, `outTangentType`, `insert`, `breakdown` |
| `keyframe` | `edit`, `time`, `float`, `index`, `timeChange`, `valueChange`, `absolute`, `relative`, `breakdown`, `attribute`, `animation`, `option` `over` |
| `cutKey` | `time`, `float`, `index`, `attribute`, `animation`, `selected`, `clear`, `option` `keys` or `curve` |
| `selectKey` | `time`, `float`, `index`, `attribute`, `addTo`, `toggle`, `remove`, `replace`, `clear`, `keyframe` |
| `copyKey` | `time`, `float`, `index`, `attribute`, `animation`, `selected`, `option` `keys` or `curve`, `controlPoints`, `shape`, `hierarchy` none |
| `pasteKey` | `time`, `attribute`, `option` `insert`, `replace`, `replaceCompletely` or `merge`, `timeOffset`, `valueOffset`, `copies`, `connect` |
| `filterCurve` | `filter` euler, `startTime`, `endTime` |
| `keyTangent` | `edit` with `time`, `float`, `index`, `inTangentType`, `outTangentType`, `inAngle`, `outAngle`, `inWeight`, `outWeight`, `ix`, `iy`, `ox`, `oy`, `absolute`, `relative`, `lock`, `weightLock`, `weightedTangents`, `attribute`, `animation`, `selected`, `stepAttributes`, and `global` with `inTangentType` and `outTangentType` |
| `setDrivenKeyframe` | `currentDriver`, `driverValue`, `value`, `inTangentType`, `outTangentType`, `attribute` |
| `setInfinity` | `preInfinite`, `postInfinite`, `query`, `attribute` |
| `currentTime` | a time, `edit`, `update` |
| `namespace` | `addNamespace` with `parent`, `setNamespace`, `exists`, `rename`, `moveNamespace` with `force`, `removeNamespace` with `mergeNamespaceWithRoot`, `mergeNamespaceWithParent`, `deleteNamespaceContent`, `relativeNames` off and its `query` |
| `animLayer` | a name, or `edit` of a layer, with `parent` for a new one, `attribute`, `addSelectedObjects`, `removeAttribute`, `mute`, `lock`, `solo`, `weight`, `override`, `passthrough`, `selected`, `preferred` |
| `filePathEditor` | `replaceString` of the plugs named, `refresh` |
| `duplicate` | `name`, `returnRootsOnly`, `renameChildren`, `parentOnly`, `inputConnections` |
| `instance` | `name` |
| `expression` | `string`, `object`, `name`, `unitConversion`, `shortNames`, and `query` with `string`, `object` |
| `reorder` | `front`, `back`, `relative` |
| `curve` | `degree`, `point`, `knot`, `name` |
| `joint` | `name`, `position`, `absolute`, `relative`, `radius`, `orientation`, `scaleCompensate`, `degreeOfFreedom`, and `edit` with `radius`, `scaleCompensate`, `degreeOfFreedom`, `setPreferredAngles`, `orientJoint` xyz, `secondaryAxisOrient` y or z up or down, `zeroScaleOrient`, `children` |
| `bakeResults` | `attribute`, `time`, `sampleBy`, `simulation`, `preserveOutsideKeys`, `sparseAnimCurveBake`, `disableImplicitControl`, `shape`, `minimizeRotation`, `removeBakedAttributeFromLayer`, `removeBakedAnimFromLayer`, and `bakeOnOverrideLayer`, `controlPoints`, `smart` off |
| `renameAttr` | an attribute the file adds |
| `makeIdentity` | `apply`, `translate`, `rotate`, `scale`, `jointOrient`, `preserveNormals` |
| `delete` | `constructionHistory` of shapes whose history this library computes, `channels`, `staticChannels`, `inputConnectionsAndNodes`, `constraints`, `timeAnimationCurves`, `unitlessAnimationCurves` |
| `warning`, `error` | `noContext`, `showLineNumber` |
| `refresh` | `force`, `currentView`, `suspend` |
| `dgdirty` | `allPlugs`, `propagation` |
| `help` | `popupMode` and its `query` |
| `evaluationManager` | `mode` `off`, and `query` of `mode` and `enabled` |
| `cycleCheck` | `evaluation` and its `query` |
| `reference` | `isNodeReferenced` |
| `file` | `reference` with `namespace`, `defaultNamespace`, `renamingPrefix`, `mergeNamespacesOnClash`, `deferReference`, `referenceNode`, `groupReference`, `groupName`, `returnNewNodes`, `loadReferenceDepth`, `type`, `options`; `loadReference` with `loadReferenceDepth`, `returnNewNodes`; `unloadReference`; `removeReference` and `importReference` with `referenceNode`; `cleanReference`; `import` with `type`, `namespace`, `defaultNamespace`, `usingNamespaces`, `mergeNamespacesOnClash`, `renamingPrefix`, `renameAll`, `preserveReferences`, `loadNoReferences`, `loadReferenceDepth`, `groupReference`, `groupName`, `returnNewNodes`, `options`; `edit` with `namespace`; `exportSelected`, `exportSelectedStrict` and `exportAll` with `type`, `force`, `preserveReferences`, `constructionHistory`, `channels`, `constraints`, `expressions`, `shader`, `options` |
| `referenceEdit` | `removeEdits` with `successfulEdits`, `failedEdits`, `editCommand`, `onReferenceNode` |
| `pickWalk` | `direction` |
| `objectCenter` | `gl`, `local`, `x`, `y`, `z` |
| `scaleKey` | `time`, `float`, `index`, `attribute`, `animation`, `selected`, `newStartTime` with `newEndTime`, `newStartFloat` with `newEndFloat`, `valueScale`, `valuePivot`, `timeScale`, `timePivot`, `floatScale`, `floatPivot`, `includeUpperBound` |
| `directionalLight`, `ambientLight`, `pointLight`, `spotLight` | `name`, `intensity`, `rgb`, `ambientShade`, `coneAngle`, and `query` or `edit` of those values |
| `displayPref` | `materialLoadingMode` and its `query` |
| `upAxis` | `axis` and its `query` |
| `selectMode` | `object`, `component` and their `query` |
| `selectPref` | `trackSelectionOrder`, `selectTypeChangeAffectsActive` and their `query` |
| `internalVar` | `userTmpDir` |
| `hilite` | `replace`, `toggle`, `unHilite` |
| `editRenderLayerGlobals` | `currentRenderLayer` the default layer, and its `query` |
| `colorManagementPrefs` | `query` of `cmEnabled`, `cmConfigFileEnabled`, `configFilePath`, `viewTransformName`, `renderingSpaceName`, `outputTransformEnabled`, `outputTransformName`, `displayName`, `viewName`, `edit` of `cmEnabled` and `outputTransformEnabled`, those of the output with `outputTarget` too |
| `displaySmoothness` | `polygonObject` and its `query`, `divisionsU`, `divisionsV`, `pointsWire`, `pointsShaded`, which meshes ignore |
| `undo` | refused |
| `redo`, `flushUndo` | nothing to redo or flush |
| `loadPlugin` | `quiet` |
| `autoKeyframe` | `state` |
| `evalDeferred` | a callable, `lowestPriority`, `lowPriority` |
| `undoInfo` | `openChunk`, `closeChunk`, `chunkName`, and `query` of `state`, `stateWithoutFlush`, `redoQueueEmpty`, `undoQueueEmpty`, `undoName`, `redoName` |
| `optionVar` | `intValue`, `floatValue`, `stringValue`, `intValueAppend`, `floatValueAppend`, `stringValueAppend`, `query`, `exists`, `remove`, `clearArray` |
| `playbackOptions` | `edit`, `minTime`, `maxTime`, `animationStartTime`, `animationEndTime`, and `query` of those, `by` and `playbackSpeed` |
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
| `skinCluster` | `edit` with `addInfluence`, `removeInfluence`, `weight` 0, `lockWeights`, `forceNormalizeWeights`, `recacheBindMatrices`, `selectInfluenceVerts`, `addToSelection`, and a mesh with no history bound to joints with `toSelectedBones`, `name`, `maximumInfluences`, `dropoffRate`, `bindMethod` 0 or 1, `normalizeWeights` 1, `obeyMaxInfluences`, `weightDistribution` 0, `removeUnusedInfluence` off |
| `blendShape` | a mesh with `name`, `origin`, `topologyCheck`, `frontOfChain`, `automatic`, `inBetween`, and `edit` with `weight`, `target`, `inBetween` and `inBetweenType` for one between |
| `cluster` | meshes, curves, surfaces and lattices, some of their points, or nothing, with `name`, `relative`, `envelope`, `ignoreSelected`, and `edit` with `geometry` |
| `percent` | a cluster or a delta mush and vertices, with `value`, `addPercent`, `multiplyPercent` |
| `lattice` | a mesh, a curve, a surface, some of its points, or nothing, with `name`, `divisions`, `ldivisions`, `objectCentered`, `outsideLattice`, `ignoreSelected`, `scale`, `rotation` |
| `reorderDeformers` | two deformers of one mesh's chain and the mesh |
| `deltaMush` | a mesh with `name`, `smoothingIterations`, `smoothingStep`, `pinBorderVertices` |
| `deformer` | `type` deltaMush on a mesh, with `name` and the flags of `deltaMush`, and `edit` with `geometry` and `remove`, `query` with `geometry` and `geometryIndices` |
| `copySkinWeights` | `sourceSkin` and `destinationSkin` or two meshes, `noMirror`, `surfaceAssociation` closestPoint or closestComponent, `influenceAssociation`, `normalize`, between meshes whose points are in the same places |
| `polyColorPerVertex` | `colorRGB`, `alpha`, `notUndoable`, on a mesh with no history or some of its vertices |
| `polyPlane` | `name`, `width`, `height`, `subdivisionsX`, `subdivisionsY`, `axis`, `createUVs` 1 or 2, `constructionHistory` |
| `polyCube` | `name`, `width`, `height`, `depth`, `subdivisionsX`, `subdivisionsY`, `subdivisionsZ`, `axis`, `createUVs` 0 to 4, `constructionHistory` |
| `polySphere` | `name`, `radius`, `subdivisionsX`, `subdivisionsY`, `subdivisionsAxis`, `subdivisionsHeight`, `axis`, `createUVs` 0 to 2, `constructionHistory` |
| `circle` | `name`, `radius`, `normal`, `normalX`, `normalY`, `normalZ`, `center`, `centerX`, `centerY`, `centerZ`, `sections`, `degree` 1 or 3, `constructionHistory` |
| `ikHandle` | `startJoint`, `endEffector`, `name`, `solver` `ikRPsolver` or `ikSCsolver`, and `edit` with `enableHandles`, `disableHandles` |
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
| `polySelect` | `edgeLoop`, `edgeRing`, `edgeBorder`, `edgeLoopOrBorder`, `edgeLoopPath`, `edgeRingPath`, `edgeBorderPath`, `shortestEdgePath`, `extendToShell`, `asSelectString`, `noSelection`, `add`, `deselect`, `replace`, `toggle` |
| `polySelectSp` | `loop`, `ring` |
| `polySelectConstraint` | `mode` 0 or 3, `type`, `where`, `size`, `order`, `orderbound`, `length`, `lengthbound`, `disable` |
| `polyEditUV` | `uValue`, `vValue`, `angle`, `scaleU`, `scaleV`, `pivotU`, `pivotV`, `relative`, `uvSetName`, on a mesh with no history |
| `polyMoveVertex` | `localTranslateZ` with `constructionHistory` off |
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
| `matchTransform` | `position`, `rotation`, `scale`, `pivots`, `rotatePivot`, `scalePivot`, and one axis of the first three (`positionX`) |
| `unloadPlugin` | `force` |
| `parentConstraint`, `pointConstraint`, `orientConstraint`, `aimConstraint`, `scaleConstraint`, `poleVectorConstraint` | `name`, `weight`, `maintainOffset`, `offset`, `skip`, `skipTranslate`, `skipRotate`, and `edit` with `weight`, `remove`, or `offset` of a point or an orient constraint |
| `aimConstraint` | also `aimVector`, `upVector`, `worldUpVector`, `worldUpType`, `worldUpObject` |
| `camera` | `name`, `edit`, `filmFit`, `overscan`, `horizontalFilmOffset`, `verticalFilmOffset`, `lockTransform`, `cameraScale`, `focalLength`, `horizontalFilmAperture`, `verticalFilmAperture`, `nearClipPlane`, `farClipPlane`, `orthographic`, `orthographicWidth`, `centerOfInterest`, `lensSqueezeRatio`, `motionBlur`, `shutterAngle`, `panZoomEnabled`, `horizontalPan`, `verticalPan`, `zoom`, `horizontalShake` |

## Reference

::: py_maya_scene.commands.Commands
    options:
      heading_level: 3
