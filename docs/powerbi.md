# Power BI exports and connections

Stage 1 writes one CSV per analytical view under `exports/powerbi/`. In Power BI Desktop, use **Get data → Text/CSV**, select each export, confirm UTF-8 and comma delimiters, and load the tables. Money columns are integer cents; divide by 100 for display as currency. Recompute percentages from summed numerator/denominator fields when making filtered visuals.

For direct MySQL use, choose **Get data → MySQL database**, enter the host and database from `.env`, provide credentials through the protected connector credential prompt, and import the five views. The local run defaults to SQLite; direct MySQL connectivity was not available in this environment.
