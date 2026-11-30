# Tool Contracts

所有工具共享返回结构：

```json
{
  "ok": true,
  "data": {},
  "error": null,
  "source": "PubMed",
  "retrieved_at": "2026-11-30T00:00:00+08:00"
}
```

错误结构：

```json
{
  "ok": false,
  "data": null,
  "error": {
    "code": "NOT_FOUND",
    "message": "No matching gene was found",
    "retryable": false,
    "suggestions": []
  },
  "source": "NCBI",
  "retrieved_at": "2026-11-30T00:00:00+08:00"
}
```

## resolve_gene

输入：

```json
{
  "gene_symbol": "TP53",
  "species": "human"
}
```

输出：

```json
{
  "gene_id": "7157",
  "official_symbol": "TP53",
  "species": "human",
  "aliases": ["P53", "TRP53"],
  "source_url": "https://..."
}
```

## search_literature

输入：

```json
{
  "query": "TP53 cancer",
  "date_from": "2026-09-01",
  "max_results": 5,
  "sort": "pub_date_desc"
}
```

输出：

```json
{
  "pmids": ["12345678"],
  "count": 1
}
```

## get_article_details

输入：

```json
{
  "pmids": ["12345678"]
}
```

输出包含：

- PMID
- title
- journal
- publication_date
- doi
- abstract
- source_url

## get_sequence

输入：

```json
{
  "gene_id": "7157",
  "species": "human",
  "sequence_type": "cdna",
  "format": "fasta"
}
```

输出：

- accession
- sequence_type
- length
- artifact_path
- source_url
- checksum

完整序列不直接返回给模型。

## 统一错误码

```text
TIMEOUT
RATE_LIMITED
UPSTREAM_UNAVAILABLE
INVALID_ARGUMENT
INVALID_MODEL_OUTPUT
NOT_FOUND
AMBIGUOUS_ENTITY
PERMISSION_DENIED