# LLM4GIS 论文日报

每天自动抓取新论文 → LLM 按你的研究兴趣打分筛选 → 对高分论文下载全文做中文精读 → 发布到 GitHub Pages。

```
GitHub Actions (每天 09:30 北京时间)
  ├─ 抓取: arXiv API (分类+关键词) / 期刊 RSS / OpenAlex 关键词检索
  ├─ 去重: state/seen.json（已筛过的不会再出现）
  ├─ 筛选: LLM 批量打分 0-10、打标签、一句话概括、筛选理由
  ├─ 精读: 分数 ≥ 7.5 的论文下载 PDF 全文 → LLM 写结构化中文解读
  └─ 写入 docs/data/ 并 commit → GitHub Pages 自动更新
```

## 部署步骤

1. 在 GitHub 新建一个仓库（例如 `paper-daily`），把本文件夹推上去：
   ```powershell
   git init; git add .; git commit -m "init"; git branch -M main
   git remote add origin https://github.com/<你的用户名>/paper-daily.git; git push -u origin main
   ```
2. 仓库 **Settings → Secrets and variables → Actions**：
   - **Secrets** 新建 `LLM_API_KEY`（你的 API Key）
   - **Variables**（可选，不填则用 `config.yaml` 里的值）：`LLM_BASE_URL`、`LLM_SCREEN_MODEL`、`LLM_DEEP_MODEL`
3. **Settings → Pages**：Source 选 *Deploy from a branch*，Branch 选 `main`，目录选 `/docs`。
4. **Settings → Actions → General → Workflow permissions** 选 *Read and write permissions*。
5. **Actions** 页面手动运行一次 *Daily papers*（首次可把回看天数设为 7）。完成后访问 `https://<你的用户名>.github.io/paper-daily/`。

> 注意：免费账户的 GitHub Pages 需要仓库为 public（数据都是公开论文，问题不大；API Key 存在 Secrets 里不会泄露）。

## 调整关注方向

全部在 [config.yaml](config.yaml)：
- `interests`：给 LLM 看的研究兴趣画像，筛选和精读都依赖它，写得越具体越准
- `tags`：标签集合（网站可按标签过滤）
- `screening`：推荐/精读阈值，每天最多推荐 15 篇、精读 5 篇
- `sources`：arXiv 分类与关键词、期刊 RSS（IJGIS / IJDE / GSIS / CEUS / SCS）、OpenAlex 检索词
- `llm`：OpenAI 兼容接口地址和模型（DeepSeek / 通义 / Kimi / OpenAI 等）

## 本地运行

```powershell
pip install -r requirements.txt
python -m paperdaily.main   # 自动读取本地 .env 里的 LLM_API_KEY（.env 不会上传）
python -m http.server 8765 --directory docs   # 打开 http://localhost:8765
```
`python -m paperdaily.main --no-llm` 只测试抓取和网站，不调用 LLM，也不写去重记录。

## 费用估算

每天约 30–150 篇筛选（8 篇一批，约 5–20 次调用）+ 每天最多 5 篇全文精读（每篇约 2–3 万 token 输入）。
用 DeepSeek 之类的模型，每天大约几毛钱人民币；首日因为 RSS 积压会多一些。

## 已知限制

- 期刊论文多数只能拿到摘要，精读会注明“仅基于摘要”；arXiv 和开放获取论文可以读全文。
- Elsevier / T&F 的 RSS 偶尔会对 GitHub 的服务器限流，失败时会跳过该源，不影响其他来源。
