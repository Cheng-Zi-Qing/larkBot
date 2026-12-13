# tools_custom

本机私有的工具扩展，不进 git。bot 启动时，在全部内置工具注册之后，按文件名顺序加载这里每个不以 `_` 开头的 `*.py`。

- 用法：把 `example.py.txt` 复制成 `my_tool.py`，改名字和实现
- 模块里用 `tools.register(tools.ToolDef(...))` 注册工具；不写 `area` 时是 `custom`，所有角色都会加载（仍按 `category` 过滤，比如 `communicate` 类只有助理角色加载）；写了 `area` 就必须是 `tools.TOOL_AREAS` 里的值，否则整个模块回滚
- 某个模块加载失败（抛异常、含 sys.exit、与已有工具同名、schema 不合格）时，整个模块的注册会回滚，日志里有 `bot.custom_tool_failed`、`bot.custom_tool_conflict` 或 `bot.custom_tool_invalid`，其余模块和 bot 照常启动
- 目录位置由 `TOOLS_CUSTOM_DIR` 配置，默认 `./tools_custom`
