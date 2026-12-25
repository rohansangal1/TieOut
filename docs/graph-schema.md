# Graph schema

This schema is used for both the synthetic answer key (`answer_key/graph.json`) and, later, the Neo4j graph the parser builds. Keeping them identical lets the evaluator compare the two directly.

## Node labels

| Label | ID format | Key properties |
| --- | --- | --- |
| `Firm` | `firm:<slug>` | name |
| `Person` | `person:<id>` | name, role |
| `Company` | `company:<ticker>` | name, sector, fictional (bool) |
| `DataSource` | `source:<provider>:<ticker>:<field>` | provider (edgar, price, macro, seed), field, period |
| `Workbook` | `wb:<ticker>` | company ticker |
| `WorkbookVersion` | `wbv:<ticker>:v<n>` | version, quarter, file_name, author |
| `Sheet` | `sheet:<ticker>:v<n>:<Sheet>` | name, hidden |
| `Concept` | `concept:<ticker>:v<n>:<slug>` | name, sheet, range |
| `Cell` | `cell:<ticker>:v<n>:<Sheet>!<A1>` | sheet, addr, name (row label), kind (input or formula), formula, value, column_header (nearest text above it in the column, such as "Year 2"; product graph only) |
| `Range` | `range:<ticker>:v<n>:<Sheet>!<ref>` | sheet, ref (`B:B`, `3:3` or a range over 20,000 cells); one node per range per version, however many formulas read it |
| `ExternalRef` | `external:[<file>]<Sheet>!<A1>` | target, exists |
| `Decision` | `decision:<quarter>:<ticker>` | action (buy, add, trim, sell, hold), rationale |
| `Trade` | `trade:<n>` | side, shares, price, date |
| `Position` | `position:<ticker>:<quarter>` | shares, market value, weight |
| `RiskLimit` | `limit:<slug>` | kind, threshold |
| `Document` | `doc:<kind>:<slug>` | kind (memo, committee_note, investor_letter), path |
| `Email` | `email:<n>` | subject, date |

## Relationship types

| Relationship | From → To | Meaning |
| --- | --- | --- |
| `DEPENDS_ON` | Cell → Cell, Range or ExternalRef; Range → Cell | A formula references another cell or a whole column/row; a range depends on each filled cell inside it. Lineage and ripple walk through a Range but never count it as a cell or list it as an input, and `tieout eval graph` scores an edge into a Range as edges to the cells it holds |
| `SOURCED_FROM` | Cell → DataSource | An input cell's value came from outside data |
| `PART_OF` | Cell → Concept | The cell belongs to a named block |
| `IN_SHEET` | Concept, Cell or Range → Sheet | |
| `IN_VERSION` | Sheet → WorkbookVersion | |
| `VERSION_OF` | WorkbookVersion → Workbook | |
| `PREVIOUS_VERSION` | WorkbookVersion → WorkbookVersion | Newer → older |
| `MODELS` | Workbook → Company | |
| `AUTHORED_BY` | WorkbookVersion, Document, Email → Person | |
| `JUSTIFIED_BY` | Decision → WorkbookVersion | The model version behind a decision |
| `MADE_BY` | Decision → Person | |
| `RESULTED_IN` | Decision → Trade | |
| `EXECUTED_BY` | Trade → Person | |
| `CHANGES` | Trade → Position | |
| `IN_COMPANY` | Position → Company | |
| `COUNTS_AGAINST` | Position → RiskLimit | |
| `CITES` | Document, Email, Decision → Cell | A number in the text (or the decision's basis) quotes this cell; property `quoted_value` |
| `ABOUT` | Document → Company | |
| `ATTACHES` | Email → WorkbookVersion | |
| `SENT_TO` | Email → Person | |

## Example queries (Cypher)

Where did a target price come from?

```cypher
MATCH p = (c:Cell {id: 'cell:NWAP:v3:Valuation!C16'})-[:DEPENDS_ON*1..12]->(src)
WHERE NOT (src)-[:DEPENDS_ON]->()
RETURN p
```

Everything downstream of an input, across roles:

```cypher
MATCH (c:Cell {id: 'cell:NWAP:v3:Inputs!C20'})<-[:DEPENDS_ON*0..12]-(x:Cell)<-[:CITES]-(d)
RETURN DISTINCT labels(d), d.id
```
