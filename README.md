# htmlspecs-multipage

把 [htmlspecs.com](https://htmlspecs.com/) 的 **单页版** 中文 HTML 标准，自动切成 **多页版** 并同时产出 **EPUB**，用 GitHub Actions 每天跟版。

上游只提供单页版（17.7 MB 一个文件），手机上打开很吃力；这个仓库补上分章版本。

## 产出

| 路径 | 内容 |
|---|---|
| `dist/multipage/` | 按章节切分的 HTML，每章一个文件，带上一页/下一页和总目录 |
| `dist/images/` | 内嵌图片（42 张，从上游拉取后本地化） |
| `dist/HTML标准中文版.epub` | 整本 EPUB3（约 2.9 MB，27 个文件） |
| `dist/index.html` | 跳转到 `multipage/` |

## 工作原理

1. 抓 `https://htmlspecs.com/` 首页（就是整本单页版）
2. 取整页 MD5 与上次比较，**没变就直接退出**，不浪费构建
3. 按 `<h2>` 切章；单个章节超过 25 万字符时再按 `<h3>` 继续切（"HTML 的元素"会切成 4 份）
4. 建立 `id → 文件` 映射，把 4 万多处页内锚点重写成跨页链接
5. 下载并本地化全部图片
6. 同时生成 EPUB3（nav + ncx 双目录，兼容老阅读器）

## 本地运行

```bash
pip install lxml
python3 build.py                       # 抓官网，有变化才构建
python3 build.py --force               # 强制重建
python3 build.py --local single.html   # 用本地文件调试
python3 build.py --out dist            # 指定输出目录
```

首次构建约 1 分钟，其中大部分时间在下载 42 张图片，纯页面切分只要 2 秒。