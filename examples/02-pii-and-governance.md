# What sensitive or PII-tagged columns exist in the customer domain?

> Captured from a live run against DataHub Core with the `showcase-ecommerce` datapack loaded.
> Model: `gemini-3.5-flash-lite`.

## Catalog tools the agent called

| # | Tool | Arguments |
|---|------|-----------|
| 1 | `get_entities` | `{"urns": ["urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.customers,PROD)"]}` |

## Answer

Based on the DataHub catalog metadata, the primary source dataset containing customer demographic and contact information in the **Order Entry** domain/ecosystem is the **`customers`** dataset:

* **Name:** `customers`
* **URN:** `urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.order_entry_db.order_entry.customers,PROD)`
* **Platform:** dbt / Snowflake (Source table)
* **Domain:** Order Entry (`urn:li:domain:b2fd91.1caf2b7c-ca73-4708-bdec-6687d78cab0e`)
* **Classification:** Tagged with **PII** (Personally Identifiable Information) and **GDPR** terms.

---

### Sensitive & PII-Tagged Columns in `customers`

| Column Path | Data Type | Description |
| :--- | :--- | :--- |
| `cust_first_name` | TEXT | Customer first name *(Direct PII)* |
| `cust_last_name` | TEXT | Customer last name *(Direct PII)* |
| `cust_email` | TEXT | Customer email address *(Direct PII)* |
| `phone_number` | TEXT | Customer contact phone number *(Direct PII)* |
| `dob` | TEXT | Customer date of birth *(Indirect PII)* |
| `address_line1` | TEXT | First line of customer primary address *(Direct PII)* |
| `address_line2` | TEXT | Second line of customer primary address *(Direct PII)* |
| `address_line3` | TEXT | Third line of customer primary address *(Direct PII)* |
| `town_city` | TEXT | Town or city of customer primary address *(Indirect PII)* |
| `zipcode` | NUMBER | Postal code of customer primary address *(Indirect PII)* |

---

### Downstream Models Containing These PII Columns

Because `customers` is joined into broader models, these PII columns also flow into downstream analytical models such as:

* **`order_details`** (`urn:li:dataset:(urn:li:dataPlatform:dbt,b2fd91.ORDER_ENTRY_DB.analytics.order_details,PROD)`)
  * Includes columns: `cust_first_name`, `cust_last_name`, `cust_email`, `phone_number`, plus billing and shipping address fields.
  * Tagged with the **`PII_Data`** tag and classified under **PII / GDPR** glossary terms.
