let
    Source = Csv.Document(
        Web.Contents("https://kenya-financial-analytics.vercel.app/api/powerbi"),
        [Delimiter = ",", Columns = 13, Encoding = 65001, QuoteStyle = QuoteStyle.Csv]
    ),
    Headers = Table.PromoteHeaders(Source, [PromoteAllScalars = true]),
    Types = Table.TransformColumnTypes(Headers, {
        {"Observation Date", type date}, {"Series Type", type text}, {"Instrument", type text},
        {"Tenor (Days)", Int64.Type}, {"Value", type number}, {"Unit", type text},
        {"Price per KES 100", type number}, {"Amount Offered (KES)", type number},
        {"Amount Accepted (KES)", type number}, {"Issue Number", type text},
        {"Published Source", type text}, {"Source URL", type text}, {"Imported At", type datetimezone}
    })
in
    Types
