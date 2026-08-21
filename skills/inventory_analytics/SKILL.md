# inventory_analytics

适用于库存量、预留量、可用库存和区域/类目库存分析。

- 允许 View：`inventory`
- 默认时间维度：`inventory.snapshot_date`
- 默认优先使用 `inventory.stock_available`。
- 不直接查询库存明细或生成 SQL。
