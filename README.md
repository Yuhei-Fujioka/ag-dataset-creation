# ag-data-op — Blind-Data Agent-Driven Complex Dataset Engineering Repository

将来の **1TB規模 医療・健保レセプト（Claims）データ処理（TTE / CCW 等）** に向け、生データを一切見せず「仕様書＋統計情報のみ」で複雑なデータ加工パイプラインを自律実装・検証するための **Skill / Hook / Harness / Test** ノウハウ構築リポジトリです。

詳細設計・未決定事項レジスタ（TBD）は [docs/agent-dataset-plan.html](docs/agent-dataset-plan.html) を参照してください。

## セットアップ（初回）

```bash
./scripts/init.sh
```

## Vault データ準備（人間／セットアップ側のみ実行）

### A. すぐ動かす場合（GSDMスキーマ準拠 Bootstrapデータ）
```bash
uv run python .vault/ingest_obfuscate/prepare_data.py --mode bootstrap --scale mini
# 200-500MB規模のPoCデータを作る場合: --scale full
```

### B. 実際の USAspending 公開バルクデータを取り込む場合
```bash
uv run python .vault/ingest_obfuscate/download_usaspending.py --start-date 2022-01-01 --end-date 2022-03-31 --agency 75
uv run python .vault/ingest_obfuscate/prepare_data.py --mode usaspending-csv --raw-dir .vault/raw_downloads
```

## 開発フロー（Design Gate 1回確認 ＋ 自律ループ）

1. **Agentへタスク投入**：`specs/task_L1_spec.md`（〜`L4`）と `specs/schema.md`、`specs/profile_dev.json` を読ませ、`workspace/designs/design_l1.md` を作成させる。
2. **Design Gate 承認（人間）**：設計書と仕様-統計矛盾の質問を確認し、承認ファイルを発行：
   ```bash
   touch workspace/designs/design_l1.approved
   ```
3. **自律実装・Track B 検証**：Agentは `./scripts/check.sh L1` が全通過するまで自律で実装・単体/変成テスト・WAPブラインド実行を繰り返す。
4. **Track A 採点（人間／評価者のみ）**：
   ```bash
   uv run harness eval-hidden --task L1
   ```
   テストスイート自体の健全性証明（Bidirectional Proofing）：
   ```bash
   uv run harness eval-hidden --task L1 --prove
   ```

## Hook 構成（Phase 2 比較実験の1行ON/OFF）

`harness/hooks/hooks_config.yaml` のリストから任意のHook名をコメントアウトするだけで、コード変更なしにアブレーション実験を実行できます（Antigravity `.agents/hooks.json`・Claude Code `.claude/settings.json` 両対応）。
