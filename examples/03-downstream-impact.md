# If the raw orders table breaks tomorrow, which dashboards go down?

> Captured from a live run against DataHub Core with the `showcase-ecommerce` datapack loaded.
> Model: `gemini-3.5-flash-lite`.

## Catalog tools the agent called

| # | Tool | Arguments |
|---|------|-----------|
| 1 | `get_lineage` | `{"urn": "urn:li:dataset:(urn:li:dataPlatform:snowflake,b2fd91.order_entry_db.order_entry.orders,PROD)", "upstream": false, "max_hops": 3}` |

## Answer

If the raw `orders` table breaks (such as the dbt source `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.orders,PROD)` or the Snowflake table `urn:li:dataset:(urn:li:dataPlatform:snowflake,b2fd91.order_entry_db.order_entry.orders,PROD)`), it will disrupt the entire downstream order entry data pipeline, stopping model refreshes and taking down all dependent BI dashboards and reports.

### Affected Dashboards & BI Assets

1. **Order Entry Dashboard** (`urn:li:dashboard:(looker,b2fd91.dashboards.53)`)
   - **Platform:** Looker
   - **Details:** Built on top of the Looker explore view `order_details` (`urn:li:dataset:(urn:li:dataPlatform:looker,b2fd91.order-entry.explore.order_details,PROD)`), which relies directly on the order ecosystem.
   - **Impacted Elements / Charts:**
     - Popular Products (`urn:li:chart:(looker,b2fd91.dashboard_elements.221)`)
     - Promotions (`urn:li:chart:(looker,b2fd91.dashboard_elements.222)`)
     - Order Mode (`urn:li:chart:(looker,b2fd91.dashboard_elements.223)`)
     - Orders by Day (`urn:li:chart:(looker,b2fd91.dashboard_elements.224)`)

2. **datahub_order_entries** (`urn:li:dashboard:(powerbi,b2fd91.reports.66666666-7777-8888-9999-000000000000)`)
   - **Platform:** Power BI
   - **Details:** Consumes downstream Snowflake analytics datasets like `ORDER_DETAILS` (`urn:li:dataset:(urn:li:dataPlatform:snowflake,b2fd91.order_entry_db.analytics.order_details,PROD)`).

3. **Tableau Order Dashboards & Embedded Sources**
   - **Platform:** Tableau
   - **Details:** Multiple Tableau data sources and workbooks (including *Orders By Day*, *Promotions*, *Order Mode*, *Top Product Category*, and custom SQL queries) that pull from the underlying `order_details` and `order_history` models will fail to load or refresh.

---

### Upstream/Downstream Flow Chain
```
[Raw Orders Source / Table] 
       ↓ (dbt / Snowflake ETL)
[order_history & order_details Models]
       ↓ 
[Looker Explores & Tableau/Power BI Datasets]
       ↓
[Order Entry Dashboard (Looker) & datahub_order_entries (Power BI)]
```
