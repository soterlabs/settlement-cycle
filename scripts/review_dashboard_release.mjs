// Reuse the deployed dashboard's validators, rows, composition and markers.
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { createHash } from "node:crypto";
import { resolve, join } from "node:path";
import { pathToFileURL } from "node:url";

const [dashboard, beforeRoot, afterRoot, output] = process.argv.slice(2);
const lib = name => import(pathToFileURL(resolve(dashboard, "src/lib", name + ".ts")));
const [
  financial, expenses, layout, values, confidence, incomeCsv,
  cashApi, cashRows, reconciliation, balanceApi, balance,
] = await Promise.all([
  "financial", "spark-expenses", "prime-reports", "statement-values", "number-confidence",
  "financial-export", "cash-flow-api", "cash-flow-rows", "cash-reconciliation",
  "balance-sheet-api", "balance-sheet",
].map(lib));

const read = file => JSON.parse(readFileSync(file, "utf8"));
const add = (data, scope, row, period, metric, section) => {
  const future = period.state === "future";
  const amount = financial.metricAmount(metric);
  data.set(JSON.stringify([...scope, row.id, period.key]), {
    label: row.label,
    parent: row.parent ?? null,
    depth: row.level,
    amount: section ? "" : future ? "—" : financial.metricExportValue(metric),
    status: section ? null : metric?.status ?? null,
    cutoff: period.actual_cutoff ?? null,
    ...confidence.numberMarkers(amount, metric, future),
  });
};

function project(root) {
  const data = new Map(), exports = {};
  if (root === "-") return {data, exports};
  const {release} = read(join(root, "current.json"));
  const manifest = read(join(root, "releases", release + ".json"));
  for (const {prime, view, year, revision} of manifest.statements) {
    const {report: raw} = read(join(root, "statements", revision + ".json"));
    let report, rows, line, csv;
    if (view === "income") {
      report = financial.validateStatement(raw, prime, year, undefined, true);
      const calendar = layout.yearMonths(year, new Date(raw.as_of + "T00:00:00Z"));
      if (report.shared_expense_input)
        report = expenses.withPrimeExpenses(prime, year, report, calendar, undefined, undefined,
          expenses.expenseReportingCutoff(prime, report));
      rows = layout.statementLines(prime, "individual", report);
      line = row => values.statementFinancialLine(report, row);
      csv = incomeCsv.statementCsvRows(prime, "individual", year, raw.as_of.slice(0, 7), calendar, report);
    } else if (view === "cash-flow") {
      report = cashApi.validateCashFlow(raw, prime, year, undefined, true);
      rows = cashRows.cashFlowStatementRows(report);
      line = row => report.lines.find(metric => metric.id === row.id);
      csv = cashApi.cashFlowApiCsv(report);
      for (const row of reconciliation.cashReconciliationRows) {
        const scope = [prime, "reconciliation"];
        for (const period of report.periods) {
          if (row.id === "reconciliation-percentage") {
            const percentage = reconciliation.cashReconciliationPercentage(report, period.key);
            data.set(JSON.stringify([...scope, row.id, period.key]), {
              label: row.label, amount: percentage.label, estimated: percentage.estimated,
              cutoff: period.actual_cutoff,
            });
          } else {
            add(data, scope, row, period, line(row)?.values[period.key], false);
          }
        }
        if (row.id !== "reconciliation-percentage")
          add(data, scope, row, {key: "total"}, line(row)?.total, false);
      }
    } else {
      report = balance.comparableBalanceSheet(balanceApi.validateBalanceSheet(raw, prime, year, undefined, true));
      rows = balance.balanceSheetRows(report);
      line = row => report.lines.find(metric => metric.id === row.id);
      csv = balance.balanceSheetCsv(report);
    }
    exports[prime + "/" + view] = createHash("sha256").update(JSON.stringify(csv)).digest("hex");
    for (const row of rows) {
      const item = line(row);
      const section = row.kind === "section" || row.structural;
      for (const period of report.periods)
        add(data, [prime, view], row, period, item?.values[period.key], section);
      add(data, [prime, view], row, {key: "total"}, item?.total, section);
    }
  }
  return {data, exports};
}

const before = project(beforeRoot);
const after = project(afterRoot);
const changes = [...new Set([...before.data.keys(), ...after.data.keys()])].sort()
  .flatMap(key => {
    const previous = before.data.get(key) ?? null;
    const current = after.data.get(key) ?? null;
    return JSON.stringify(previous) === JSON.stringify(current) ? []
      : [{scope: JSON.parse(key), before: previous, after: current}];
  });
mkdirSync(output, {recursive: true});
writeFileSync(join(output, "statement-cell-changes.json"), JSON.stringify(changes, null, 2) + "\n");
writeFileSync(join(output, "statement-csv-checksums.json"),
  JSON.stringify({before: before.exports, after: after.exports}, null, 2) + "\n");
const scopes = new Map();
for (const {scope: [prime, statement]} of changes) {
  const key = prime + " / " + statement;
  scopes.set(key, (scopes.get(key) ?? 0) + 1);
}
const summary = [
  "### Financial statement changes",
  "",
  "| Prime / statement | Changes |",
  "| --- | ---: |",
  ...[...scopes].map(([key, count]) => `| ${key} | ${count} |`),
  ...(scopes.size ? [] : ["| All scopes | 0 |"]),
  "",
  "Download the review artifact for amounts, cutoffs, coverage and estimate markers by cell.",
];
writeFileSync(join(output, "summary.md"), summary.join("\n") + "\n");
