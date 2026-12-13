# 抒情簿

个人思考记录阅读器 — PWA 应用

![预览](assets/preview.png)

## 维护流程

修改 Excel 后，打开命令行执行：

```
cd /d D:\Windows\GreenSweet\小本本备份\抒情簿AI_Project
python scripts\export_json.py
```

情感词典是从条目里自动挖出来的，Excel 或条目变动后重跑一次：

```
python scripts\build_sentiment.py
```

然后 commit & push 到 GitHub：

```
git add -A
git commit -m "更新"
git push
```

等待 1-2 分钟，手机打开 https://greensweet233.github.io/ShuQingBu/ 即可看到更新。

### 本地调试

```
cd /d D:\Windows\GreenSweet\小本本备份\抒情簿AI_Project
python -m http.server 8080
```

手机连同一 WiFi，浏览器打开 `http://你的电脑IP:8080` 即可访问。

## 版式方案

- `design/`：五套整体排版备选（静读 / 流 / 索引 / 书页 / 年表）→ http://localhost:8080/design/
- `simplify/`：四套「只改顶部」的简化方案（合并按钮 / 筛选即状态 / 只剩搜索 / 02+03 合并）→ http://localhost:8080/simplify/

## 文件说明

| 文件 | 用途 |
|------|------|
| `scripts/export_json.py` | Excel → JSON 转换（手动运行） |
| `scripts/build_sentiment.py` | 情感词典挖掘 + 逐条打分（手动运行） |
| `index.html` | PWA 主页面 |
| `sentiment.html` | 情感词典页（词典 / 最明亮 / 最沉暗） |
| `zettel.html` | 卡片整理页（多窗口卡片 + 无向/单向连线，单画布自动保存，JSON 导入导出） |
| `data/entries.json` | 条目数据（自动生成，勿手动编辑） |
| `data/sentiment.json` | 情感词表与打分（自动生成，勿手动编辑） |
| `sw.js` | Service Worker（离线缓存） |
| `manifest.json` | PWA 安装清单 |

## 手机安装

打开 https://greensweet233.github.io/ShuQingBu/ → Edge 菜单 → 添加到手机 → 安装
