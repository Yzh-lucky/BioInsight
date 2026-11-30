# BioInsight Evaluation Report

- Generated at: 2026-11-30T15:04:50.100751+00:00
- Cases parsed from `docs/03-evaluation.md`: 15
- Executed: 13
- Passed: 13
- Failed: 0
- Skipped: 2
- Success rate: 100.0%
- Average local harness latency: 0.004 ms
- Total tokens: 580
- Average tokens per executed case: 44.6

## Citation Integrity

All PMIDs and accessions checked by successful cases were matched against the
deterministic tool-result fixture. No external network calls are made by this report.

## Case Results

| # | Case | Status | Latency (ms) | Tokens | Detail |
|---|---|---|---:|---:|---|
| 1 | 查询人类 TP53 最新文献。 | passed | 0.014 | 40 | grounded literature and sequence result |
| 2 | 获取人类 TP53 标准转录本序列。 | passed | 0.009 | 40 | grounded literature and sequence result |
| 3 | 查询一篇文献的摘要。 | passed | 0.005 | 40 | grounded literature and sequence result |
| 4 | 同时执行文献检索和序列获取。 | passed | 0.004 | 40 | grounded literature and sequence result |
| 5 | 检索 TP53 文献后，要求翻译第一篇摘要。 | passed | 0.006 | 80 | multi-turn context resolved from stored state |
| 6 | 获取 TP53 序列后，询问序列类型。 | passed | 0.005 | 40 | multi-turn context resolved from stored state |
| 7 | 查询人类基因后，切换到小鼠同源基因。 | passed | 0.003 | 80 | multi-turn context resolved from stored state |
| 8 | 在多个 PMID 中指定第二篇文献。 | passed | 0.003 | 80 | multi-turn context resolved from stored state |
| 9 | 查询不存在的基因 TP5X。 | passed | 0.000 | 40 | gene not found is returned as NOT_FOUND |
| 10 | 检索结果为空。 | passed | 0.001 | 40 | empty search returns zero PMIDs |
| 11 | PubMed 超时。 | passed | 0.000 | 20 | PubMed timeout is retried and reported as TIMEOUT |
| 12 | NCBI 返回 429。 | passed | 0.001 | 20 | NCBI 429 is retried and reported as RATE_LIMITED |
| 13 | 模型输出非法 JSON。 | passed | 0.001 | 20 | invalid model JSON is retried then rejected |
| 14 | 用户要求论文中未报告的序列。 | skipped | 0.000 | 40 | not covered by the current MVP evaluator |
| 15 | 用户同时提到多个物种。 | skipped | 0.000 | 40 | not covered by the current MVP evaluator |

## Interpretation

- Latency is local deterministic harness latency, not external API latency.
- Token counts are fixed fixtures used to make offline evaluation reproducible.
- Cases 14 and 15 are reported as skipped rather than treated as successful.
- Failure-injection coverage is also exercised by `tests/integration/test_failures.py`.
