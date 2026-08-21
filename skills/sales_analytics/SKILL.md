# sales_analytics

适用于销售额、订单量、客单价、趋势、区域、渠道和商品分析。

- 允许 View：`sales`
- 默认销售额：`sales.net_revenue`
- 默认时间维度：`sales.order_date`
- 区域分析最多使用 1 个维度；商品分析先使用 `product_category`。
- 不直接查询商品明细，不生成 SQL，不定义指标公式。
