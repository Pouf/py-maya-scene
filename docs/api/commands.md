# Commands

`scene.cmds` takes the commands of `maya.cmds` below, with their arguments
and their flags by long or short name. A flag Maya has that is not listed
raises `NotImplementedError`, and a flag Maya does not have raises
`TypeError`, as in Maya. What a command refuses where Maya would not is
listed in [Known Limitations](../limitations.md#commands).

```python
cmds = scene.cmds
cmds.setAttr("box.translateX", 2)
print(cmds.listConnections("box", plugs=True))
scene.save_as("edited.ma")
```

## Queries

| Command | Flags |
|---|---|
| `ls` | `long`, `showType`, `dagObjects`, `assemblies`, `type`, `exactType`, `transforms`, `shapes`, `cameras`, `lights`, `geometry`, `sets`, `partitions`, `materials`, `textures`, `referencedNodes`, `readOnly`, `defaultNodes`, `lockedNodes`, `noIntermediate`, `allPaths` |
| `objExists` | |
| `nodeType` | `inherited` |
| `listRelatives` | `children`, `parent`, `allParents`, `shapes`, `allDescendents`, `fullPath`, `path`, `type`, `noIntermediate` |
| `listConnections` | `source`, `destination`, `plugs`, `connections`, `shapes`, `type`, `exactType` |
| `connectionInfo` | `isSource`, `isDestination`, `sourceFromDestination`, `destinationFromSource` |
| `isConnected` | |
| `getAttr` | `lock`, `keyable`, `channelBox`, `settable`, `type`, `asString` |
| `listAttr` | `userDefined`, `keyable`, `locked`, `channelBox` |
| `attributeQuery` | `node`, `exists`, `longName`, `shortName`, `niceName`, `attributeType`, `multi`, `indexMatters`, `keyable`, `channelBox`, `hidden`, `storable`, `readable`, `writable`, `connectable`, `usedAsFilename`, `usedAsColor`, `listParent`, `listChildren`, `listEnum`, `listDefault`, `minExists`, `maxExists`, `minimum`, `maximum`, `softMinExists`, `softMaxExists`, `softMin`, `softMax`, `categories` |
| `referenceQuery` | `filename`, `unresolvedName`, `withoutCopyNumber`, `shortName`, `referenceNode`, `namespace`, `parent`, `child`, `isLoaded`, `nodes`, `isNodeReferenced`, `editStrings`, `editNodes`, `editAttrs`, `showDagPath` |
| `sets` | `query` |
| `lockNode` | `query`, `lock` |
| `file` | `query` with `sceneName`, `type`, `reference`, `namespace`, `referenceNode`, `deferReference` |
| `fileInfo` | `query` |
| `currentUnit` | `query` with `linear`, `angle`, `time`, `fullName` |
| `namespaceInfo` | `listOnlyNamespaces` with `recurse` |

## Edits

| Command | Flags |
|---|---|
| `setAttr` | `lock`, `keyable`, `channelBox`, `type`, `clamp` |
| `connectAttr` | `force`, `nextAvailable`, `lock` |
| `disconnectAttr` | `nextAvailable` |
| `addAttr` | `longName`, `shortName`, `niceName`, `attributeType`, `dataType`, `enumName`, `parent`, `numberOfChildren`, `multi`, `indexMatters`, `defaultValue`, `minValue`, `maxValue`, `softMinValue`, `softMaxValue`, `keyable`, `hidden`, `storable`, `readable`, `writable`, `cachedInternally`, `internalSet`, `usedAsColor`, `usedAsFilename`, `disconnectBehaviour`, `category` |
| `deleteAttr` | `attribute` |
| `createNode` | `name`, `parent`, `shared`, `skipSelect` |
| `delete` | |
| `parent` | `relative`, `absolute`, `world`, `shape` |
| `rename` | `ignoreShape` |
| `lockNode` | `lock` |
| `fileInfo` | `remove` |

## Reference

::: py_maya_scene.commands.Commands
    options:
      heading_level: 3
