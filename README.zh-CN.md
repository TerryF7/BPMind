# DraftMind

[English](README.md)

基于 2026 年 KPL 规则的王者荣耀国服 BP 模拟器。支持 BO1、BO3、BO5、BO7、全局 BP、换边和对局回顾。

## 本地运行

需要 Node.js 22.13 或更高版本以及 `uv`。在 macOS、Linux 或 WSL 中，从仓库根目录执行以下命令。

```sh
uv run --no-project --python 3.12 scripts/sync_heroes.py
cd web
npm ci
npm run dev
```

开发服务器启动后，访问 [http://127.0.0.1:5173/](http://127.0.0.1:5173/)。本地运行无需 API 密钥。

## 测试与构建

在 `web/` 目录运行以下命令。

```sh
npm test
npm run build
```

构建产物位于 `web/dist/`。
