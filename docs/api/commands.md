# Commands

`scene.cmds` takes the commands of `maya.cmds` below, with their arguments
and their flags by long or short name. A flag Maya has that is not listed
raises `NotImplementedError`, and a flag Maya does not have raises
`TypeError`, as in Maya. What a command refuses where Maya would not is
listed in [Known Limitations](../limitations.md#commands).

The selection starts empty, as Maya does not save it. `select`,
`createNode`, `shadingNode` and `parent` change it, and the commands Maya
gives the selection to when they are given no node take it.

```python
cmds = scene.cmds
cmds.setAttr("box.translateX", 2)
print(cmds.listConnections("box", plugs=True))
scene.save_as("edited.ma")
```

## Queries

| Command | Flags |
|---|---|
| `ls` | `long`, `showType`, `dagObjects`, `assemblies`, `type`, `exactType`, `transforms`, `shapes`, `cameras`, `lights`, `geometry`, `sets`, `partitions`, `materials`, `textures`, `references`, `referencedNodes`, `readOnly`, `defaultNodes`, `lockedNodes`, `noIntermediate`, `allPaths`, `objectsOnly`, `flatten`, `uuid`, `recursive`, `shortNames`, `selection` |
| `objExists` | |
| `nodeType` | `inherited` |
| `objectType` | `isType`, `isAType` |
| `listRelatives` | `children`, `parent`, `allParents`, `shapes`, `allDescendents`, `fullPath`, `path`, `type`, `noIntermediate` |
| `listConnections` | `source`, `destination`, `plugs`, `connections`, `shapes`, `type`, `exactType`, `skipConversionNodes` |
| `connectionInfo` | `isSource`, `isDestination`, `sourceFromDestination`, `destinationFromSource` |
| `isConnected` | |
| `getAttr` | `lock`, `keyable`, `channelBox`, `settable`, `type`, `asString`, `multiIndices`, `size` |
| `listAttr` | `userDefined`, `keyable`, `locked`, `unlocked`, `channelBox`, `scalar`, `hasData`, `string`, `shortNames` |
| `attributeQuery` | `node`, `exists`, `longName`, `shortName`, `niceName`, `attributeType`, `multi`, `indexMatters`, `keyable`, `channelBox`, `hidden`, `storable`, `readable`, `writable`, `connectable`, `usedAsFilename`, `usedAsColor`, `listParent`, `listChildren`, `listEnum`, `listDefault`, `minExists`, `maxExists`, `minimum`, `maximum`, `softMinExists`, `softMaxExists`, `softMin`, `softMax`, `categories` |
| `referenceQuery` | `filename`, `unresolvedName`, `withoutCopyNumber`, `shortName`, `referenceNode`, `namespace`, `parent`, `child`, `isLoaded`, `nodes`, `isNodeReferenced`, `editStrings`, `editNodes`, `editAttrs`, `showDagPath`, `editCommand`, `failedEdits`, `successfulEdits`, `topReference`, `dagPath` |
| `addAttr` | `query` with every flag that makes an attribute, the `has` flags of its limits and `exists` |
| `sets` | `query` |
| `xform` | `query` with `worldSpace`, `objectSpace`, `matrix`, `translation`, `rotation`, `scale`, `shear`, `rotatePivot`, `scalePivot`, `rotateOrder` |
| `lockNode` | `query`, `lock` |
| `file` | `query` with `sceneName`, `type`, `reference`, `namespace`, `referenceNode`, `deferReference` |
| `fileInfo` | `query` |
| `currentUnit` | `query` with `linear`, `angle`, `time`, `fullName` |
| `currentTime` | `query` |
| `namespaceInfo` | `listOnlyNamespaces` with `recurse`, `currentNamespace`, `absoluteName` |

## Edits

| Command | Flags |
|---|---|
| `setAttr` | `lock`, `keyable`, `channelBox`, `type`, `clamp`, `size`, `edit` |
| `connectAttr` | `force`, `nextAvailable`, `lock` |
| `disconnectAttr` | `nextAvailable` |
| `addAttr` | `longName`, `shortName`, `niceName`, `attributeType`, `dataType`, `enumName`, `parent`, `numberOfChildren`, `multi`, `indexMatters`, `defaultValue`, `minValue`, `maxValue`, `softMinValue`, `softMaxValue`, `keyable`, `hidden`, `storable`, `readable`, `writable`, `cachedInternally`, `internalSet`, `usedAsColor`, `usedAsFilename`, `disconnectBehaviour`, `category` |
| `addAttr` | `edit` with `minValue`, `maxValue`, `softMinValue`, `softMaxValue`, `defaultValue`, `hasMinValue`, `niceName`, `enumName` |
| `deleteAttr` | `attribute` |
| `createNode` | `name`, `parent`, `shared`, `skipSelect` |
| `shadingNode` | `asShader`, `asTexture`, `asUtility`, `asLight`, `name` |
| `sets` | `name`, `empty`, `renderable`, `noSurfaceShader`, `addElement`, `remove`, `forceElement`, `edit` |
| `select` | `add`, `deselect`, `toggle`, `clear`, `replace`, `hierarchy`, `noExpand`, `allDagObjects` |
| `delete` | |
| `parent` | `relative`, `absolute`, `world`, `shape` |
| `rename` | `ignoreShape` |
| `xform` | `worldSpace`, `objectSpace`, `matrix`, `translation`, `rotation`, `scale`, `rotateOrder`, `preserve` |
| `move` | `relative`, `absolute`, `worldSpace`, `objectSpace`, `moveX`, `moveY`, `moveZ` |
| `rotate` | `relative`, `absolute` |
| `scale` | `relative`, `absolute` |
| `lockNode` | `lock` |
| `fileInfo` | `remove` |

## Reference

::: py_maya_scene.commands.Commands
    options:
      heading_level: 3
