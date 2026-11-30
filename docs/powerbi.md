# Power BI refresh workflow

## One-click snapshot export

In Kenya Financial Analytics, open **Financial Reports** and select **Download Power BI data (CSV)**. The export contains one row per FX observation or Treasury-bill auction/tenor, with the observation date, units, CBK source attribution, and imported timestamp. Import this file through Power BI Desktop's **Get data → Text/CSV** for a snapshot.

## Refreshable Power BI model

1. In Power BI Desktop, choose **Get data → Web** and connect to `https://kenya-financial-analytics.vercel.app/api/powerbi`.
2. Choose **Anonymous** authentication. Alternatively, open **Transform data → Advanced Editor** and use the query in [`../excel/KFA_MarketObservations.pq`](../excel/KFA_MarketObservations.pq), which uses the same fixed URL and normalized CSV schema.
3. Load the query, create report visuals, and save the report as `.pbix`.
4. Publish to the intended workspace. In the Power BI service, configure the semantic model's Web source credentials as **Anonymous**, then turn on scheduled refresh if the tenant and license allow it.
5. To refresh on demand, open the report in Power BI Desktop and select **Refresh**, or use the semantic model's **Refresh now** action in the Power BI service.

The endpoint is public and internet-accessible, so an on-premises data gateway is not expected for this source. The service still requires the owner to set data-source credentials and, for scheduled refresh, a workspace/capacity and tenant configuration that permits it. KFA cannot configure those tenant-owned settings or embed a hosted Power BI report without the workspace, licensing, and embed authorization being provisioned by its owner.

Power BI's legacy service-side CSV upload experience is being retired in 2026. Use the Web connector for a refreshable report; use the one-click CSV only for a local snapshot. Microsoft describes current refresh and dynamic-source behavior in its [Power BI refresh documentation](https://learn.microsoft.com/power-bi/connect-data/refresh-data).

## Important data behavior

The export reads the latest observations already stored by Kenya Financial Analytics. It does not start the protected CBK ingestion job. The report can only show newly imported CBK publications after the scheduled KFA import has stored them.
