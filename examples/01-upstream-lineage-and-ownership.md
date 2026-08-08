# Which tables feed the orders fact table, and who owns them?

> Captured from a live run against DataHub Core with the `showcase-ecommerce` datapack loaded.
> Model: `gemini-3.5-flash-lite`.

## Catalog tools the agent called

| # | Tool | Arguments |
|---|------|-----------|
| 1 | `search` | `{"filter": "entity_type = dataset", "query": "/q orders+fact"}` |
| 2 | `search` | `{"filter": "entity_type = dataset", "query": "/q orders"}` |
| 3 | `get_lineage` | `{"urn": "urn:li:dataset:(urn:li:dataPlatform:snowflake,b2fd91.ORDER_ENTRY_DB.analytics.order_details,PROD)", "upstream": true}` |
| 4 | `get_lineage` | `{"upstream": true, "urn": "urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.ORDER_ENTRY_DB.analytics.order_details,PROD)"}` |

## Answer

The analytical orders fact model (`order_details`) is built using **dbt** and combines several upstream source tables from the `order_entry` schema. 

### Upstream Feed Tables & Ownership

All of the upstream source tables feeding into the order details model are collectively owned by the **Data Platform Team** (`urn:li:corpGroup:b2fd91.ORG_DATA_PLATFORM`) and **Ian Chen** (Director of Data Engineering, URN: `urn:li:corpuser:b2fd91.EMP006`). 

Here are the specific source tables feeding the fact model:

| Table Name | Platform | Description | Owners | URN |
| :--- | :--- | :--- | :--- | :--- |
| **`orders`** | dbt / Snowflake | Contains header information for customer orders | Data Platform Team, Ian Chen (`urn:li:corpuser:b2fd91.EMP006`) | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.orders,PROD)` |
| **`order_items`** | dbt / Snowflake | Contains line items for each order | Data Platform Team, Ian Chen (`urn:li:corpuser:b2fd91.EMP006`) | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.order_items,PROD)` |
| **`customers`** | dbt / Snowflake | Customer demographic and contact information | Data Platform Team, Ian Chen, Julia Novak (`urn:li:corpuser:b2fd91.jonny1@example.com`) | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.customers,PROD)` |
| **`addresses`** | dbt / Snowflake | Customer billing and shipping address details | Data Platform Team, Ian Chen | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.addresses,PROD)` |
| **`products`** | dbt / Snowflake | Information about products available for sale | Data Platform Team, Ian Chen, Priya Sharma (`urn:li:corpuser:b2fd91.patrick1@example.com`) | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.products,PROD)` |
| **`product_categories`** | dbt / Snowflake | Hierarchical product category classification system | Data Platform Team, Ian Chen | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.product_categories,PROD)` |
| **`warehouses`** | dbt / Snowflake | Information about physical distribution centers | Data Platform Team, Ian Chen | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.warehouses,PROD)` |
| **`inventories`** | dbt / Snowflake | Tracks product inventory levels across warehouses | Data Platform Team, Ian Chen | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.inventories,PROD)` |
| **`promotions`** | dbt / Snowflake | Marketing promotions and campaigns information | Data Platform Team, Ian Chen | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.promotions,PROD)` |
| **`countries`** | dbt / Snowflake | Reference table for country information | Data Platform Team, Ian Chen | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.countries,PROD)` |
| **`regions`** | dbt / Snowflake | Regional information within countries | Data Platform Team, Ian Chen | `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.regions,PROD)` |
