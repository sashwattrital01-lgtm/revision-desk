import { useState } from "react";
import {
  ArrowDownRight,
  ArrowUpRight,
  ChevronsUpDown,
  Check,
} from "lucide-react";
import type { Meta, Profile, Row, View } from "./types";
import { get, num, pct, params, delta } from "./types";
import { largest, Marks, PaneHead } from "./visual";

const quarter = (date: string) =>
  "Q" + Math.ceil(Number(date.slice(5, 7)) / 3) + " " + date.slice(0, 4);
const signed = (v: number, digits = 2) =>
  (v > 0 ? "+" : v < 0 ? "−" : "") + num(Math.abs(v), digits);
const rate = (v: number) => num(v, 2).replace("-", "−") + "%";
const points = (v: number) => num(v, 2) + " pp";
const change = (v: number) => signed(v) + " pp";
const name = (r: Row) => (r.date < "1991-12-31" ? "Real GNP" : "Real GDP");
const outcome = (r: Row) =>
  ({
    clear: "No warning",
    confirmed_warning: "Warning held",
    missed_warning: "Warning added",
    false_alarm: "Warning lifted",
  })[String(r.scenario)] ?? "";
export const product: Profile = {
  name: "Revision Desk",
  logo: (
    <svg viewBox="0 0 40 40" xmlns="http://www.w3.org/2000/svg">
      <rect width="40" height="40" rx="9" fill="#a43f28" />
      <g
        stroke="#fff7ea"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
        fill="none"
      >
        <path d="M9 11h21M9 17h14M10 30l7-7 5 4 9-10" />
        <path d="M25 17h6v6" />
      </g>
    </svg>
  ),
  eyebrow: "United States   /   National accounts",
  title: "How growth estimates changed",
  page: "Releases",
  subtitle:
    "Trace a quarter from its first estimate to its third and test which growth warnings held up.",
  light: true,
  palette: ["#ff9d7f", "#79c9df", "#a33e26", "#17647b"],
  color: [0.62, 0.22, 0.14],
  unit: "First release",
  levelName: "Warn when growth falls below",
  groupName: "Indicator",
  stepName: "quarter",
  baseName: "Previous quarter",
  seriesName: "First releases and forecasts",
  rowName: "quarter",
  value: rate,
  levelText: rate,
  dateText: quarter,
  axis: (x) => num(x, Number.isInteger(x) ? 0 : 1) + "%",
  threshold: (d) => d.level,
  meta: async () => {
    const m = await get<Meta>("meta");
    return {
      ...m,
      source: "Philadelphia Fed · Real-time output releases",
      methodology:
        "This study keeps two questions separate. How close was the forecast to the first published estimate? Did later releases change what that estimate implied for a chosen warning level?",
      limitations:
        "The series measures real GNP through Q3 1991 and real GDP from Q4 1991. Some early third estimates repeat the second. Only quarters with three estimates and the required calendar lags can be scored. Pandemic extremes affect later error bands. A growth warning alone cannot identify a recession.",
    };
  },
  replay: (q, s) => get("replay?" + params(q), s),
  focus: (d) => largest(d.rows, (r) => Math.abs(Number(r.revision))),
  kpis: ({ data: { summary: s } }) => [
    {
      label: "Changed warnings",
      value: num(s.flips) + " / " + num(s.n),
      note:
        num(s.missed_warnings) + " added · " + num(s.false_alarms) + " lifted",
    },
    {
      label: "Mean absolute revision",
      value: points(s.mean_abs_revision),
      note: change(s.mean_revision) + " signed average",
    },
    {
      label: "Mean absolute error",
      value: points(s.mae),
      note: delta(s.mae, s.baseline_mae),
      good: s.mae === s.baseline_mae ? undefined : s.mae < s.baseline_mae,
    },
    {
      label: "Interval coverage",
      value: pct(s.coverage),
      note: "80% target · first releases",
    },
  ],
  extra: ({ row: r }) => [
    ["Second release", rate(Number(r.second))],
    ["Third release", rate(Number(r.third))],
    ["Net revision", change(Number(r.revision))],
    ["Warning status", outcome(r)],
  ],
  methods: [
    [
      "Read the releases",
      "Growth is the annualized change from the prior quarter. The revision is the third estimate minus the first, in percentage points. A third estimate can still be revised.",
    ],
    [
      "Forecast the first estimate",
      "An expanding ridge regression uses the four preceding first releases, standardized in each training window. The penalty is 10. The comparison repeats the preceding quarter’s first estimate. The forecast uses that release after publication, typically one month into the target quarter.",
    ],
    [
      "Measure uncertainty",
      "After at least 40 training quarters and 16 earlier forecast errors, the 10th and 90th percentiles of earlier errors define the band around each new forecast. The selected dates filter the evaluation without refitting the model.",
    ],
    [
      "Check the warning",
      "An estimate strictly below the chosen level triggers a warning. Compare the first and third estimates to see whether a warning appeared or disappeared. Changing the level only reclassifies outcomes.",
    ],
  ],
  sideNote:
    "The threshold applies to first and third estimates. Dates identify the quarter measured. Values before Q4 1991 refer to real GNP.",
  columns: [
    { label: "Second", render: (r) => rate(Number(r.second)) },
    { label: "Third", render: (r) => rate(Number(r.third)) },
    { label: "Revision", render: (r) => change(Number(r.revision)) },
    { label: "Outcome", render: outcome },
  ],
};

export function Inputs(_props: { v: View }) {
  return null;
}
const releases = ["First", "Second", "Third"];
function ReleaseChart({ v }: { v: View }) {
  const {
    row: r,
    data: { level },
  } = v;
  const vals = [r.actual, Number(r.second), Number(r.third)];
  const [active, setActive] = useState<number | null>(null);
  const low = Math.min(...vals, level),
    high = Math.max(...vals, level);
  const y = (x: number) => 0.15 + (0.7 * (high - x)) / (high - low || 1);
  const xs = [1 / 6, 0.5, 5 / 6];
  const shade = (n: number) => (n < level ? "var(--accent)" : "var(--second)");
  const threshold = y(level) * 100;
  return (
    <div className="releaseChart">
      <div className="releaseLabels">
        {vals.map((n, i) => (
          <div key={i}>
            <span>
              {releases[i]} <span className="suffix">release</span>
            </span>
            <strong style={{ color: shade(n) }}>{signed(n)}%</strong>
          </div>
        ))}
      </div>
      <div
        className="slope"
        style={{
          background:
            "linear-gradient(to bottom, transparent " +
            threshold +
            "%,var(--tint) " +
            threshold +
            "%)",
        }}
      >
        <svg
          className="chart"
          viewBox="0 0 600 150"
          preserveAspectRatio="none"
          aria-hidden="true"
        >
          {xs.map((a) => (
            <line
              key={a}
              x1={600 * a}
              x2={600 * a}
              y1={0}
              y2={150}
              stroke="var(--grid)"
              strokeDasharray="3,4"
              vectorEffect="non-scaling-stroke"
            />
          ))}
          <line
            x1="0"
            x2="600"
            y1={threshold * 1.5}
            y2={threshold * 1.5}
            stroke="var(--accent)"
            strokeDasharray="6,4"
            vectorEffect="non-scaling-stroke"
          />
          <polyline
            fill="none"
            points={vals
              .map((n, i) => xs[i] * 600 + "," + y(n) * 150)
              .join(" ")}
            stroke="var(--fg)"
            strokeWidth="2.2"
            strokeLinejoin="round"
            vectorEffect="non-scaling-stroke"
          />
        </svg>
        {vals.map((n, i) => (
          <button
            key={i}
            className={"dot d" + i}
            style={{
              top: y(n) * 100 + "%",
              left: xs[i] * 100 + "%",
              color: shade(n),
            }}
            aria-label={releases[i] + " estimate " + signed(n, 4) + " percent"}
            aria-expanded={active === i}
            onPointerEnter={(e) => {
              if (e.pointerType === "mouse") setActive(i);
            }}
            onPointerLeave={() => setActive(null)}
            onFocus={() => setActive(i)}
            onBlur={() => setActive(null)}
            onClick={() => setActive(i)}
            onKeyDown={(e) => {
              if (e.key === "Escape") {
                setActive(null);
                e.currentTarget.blur();
              }
            }}
          >
            <i />
            {active === i && (
              <span
                className={"bubble " + (y(n) > 0.5 ? "above" : "below")}
                role="tooltip"
              >
                <b>
                  {releases[i]} · {signed(n, 4)}%
                </b>
                {i === 0
                  ? "First estimate"
                  : signed(n - vals[i - 1], 4) + " pp since prior"}
              </span>
            )}
          </button>
        ))}
      </div>
      <div className="pathKey">
        <span>
          <i />
          Threshold {rate(level)}
        </span>
        <b className={r.flipped ? "changed" : ""}>
          {r.flipped ? <ChevronsUpDown /> : <Check />}
          {outcome(r)}
        </b>
      </div>
    </div>
  );
}
export function Detail({ v }: { v: View }) {
  const { row: r } = v;
  return (
    <>
      <PaneHead
        v={v}
        heading="Release history"
        desc={name(r) + " · annualized quarterly growth"}
      />
      <ReleaseChart v={v} key={r.date} />
      <Marks
        items={[
          ["First to second", change(Number(r.second) - r.actual)],
          ["Second to third", change(Number(r.third) - Number(r.second))],
          ["Total revision", change(Number(r.revision)), "var(--accent)"],
        ]}
      />
    </>
  );
}
export function Scenario({ v }: { v: View }) {
  const { data: d, row, select } = v;
  const flips = d.rows.filter((r) => r.flipped),
    s = d.summary;
  return (
    <div className="summary">
      <div className="line">
        <h3>Changed quarters</h3>
        <strong>{num(s.flips)}</strong>
      </div>
      {flips.length ? (
        <div className="cases">
          {flips.map((r) => (
            <button
              key={r.date}
              aria-label={quarter(r.date) + " " + outcome(r)}
              aria-pressed={row.date === r.date}
              onClick={() => select(r)}
            >
              {r.scenario === "false_alarm" ? (
                <ArrowUpRight />
              ) : (
                <ArrowDownRight />
              )}
              {quarter(r.date)}
            </button>
          ))}
        </div>
      ) : (
        <p className="noChanges">
          Every first and third estimate stayed on the same side of this
          threshold.
        </p>
      )}
      <div className="values">
        <span>Warnings added</span>
        <b>{num(s.missed_warnings)}</b>
        <span>Warnings lifted</span>
        <b>{num(s.false_alarms)}</b>
        <span>Below on both releases</span>
        <b>{num(s.confirmed_warnings)}</b>
      </div>
    </div>
  );
}
