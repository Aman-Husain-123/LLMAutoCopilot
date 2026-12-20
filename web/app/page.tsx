"use client";

import { useCallback, useEffect, useState } from "react";
import { AnimatePresence, MotionConfig, motion } from "framer-motion";
import {
  Activity,
  ArrowDownToLine,
  ArrowRight,
  ArrowUpRight,
  ChartNoAxesColumnIncreasing,
  Check,
  ChevronRight,
  CircleHelp,
  Clock3,
  Copy,
  Database,
  FlaskConical,
  Gauge,
  GitFork,
  ImagePlus,
  Layers3,
  LayoutDashboard,
  ListFilter,
  Menu,
  MessageSquare,
  Moon,
  RefreshCw,
  ScanLine,
  Send,
  SlidersHorizontal,
  Sun,
  Terminal,
  Trash2,
  X,
  Zap,
} from "lucide-react";

const tasks = [
  "extraction",
  "classification",
  "qa",
  "summarization",
  "reasoning",
  "creative",
];
const nav = [
  { name: "Overview", icon: LayoutDashboard },
  { name: "Test chatbot", icon: MessageSquare },
  { name: "Playground", icon: Terminal },
  { name: "Request log", icon: ListFilter },
  { name: "Models", icon: Layers3 },
  { name: "Routing policy", icon: SlidersHorizontal },
  { name: "Benchmarks", icon: FlaskConical },
] as const;
type View = (typeof nav)[number]["name"];
type Accounting = {
  attempts: number;
  inference_ms: number;
  unknown_usage: number;
  unknown_timing: number;
  input_tokens: number;
  output_tokens: number;
  modeled_cost_usd: number | null;
  provider_charge_usd: number | null;
  estimated_token_cost_usd?: number | null;
  complete: boolean;
};
type Stats = {
  total: number;
  successful: number;
  errors: number;
  accounting: Accounting;
  models: Record<string, number>;
  tiers: Record<string, number>;
  verification: Record<string, number>;
  quality_by_mode: Record<string, Record<string, number>>;
  evaluated: number;
  pass_rate: number | null;
  coverage: number | null;
  fallbacks: number;
  corrections: number;
  background_failures: number;
  p50_ms: number | null;
  p95_ms: number | null;
};
type RequestRow = {
  request_id: string;
  task_type: string;
  created_at: number;
  status: string;
  model: string | null;
  tier: string | null;
  latency_ms: number | null;
  verification: string | null;
  version: number;
};
type RegistryModel = {
  id: string;
  rank: number;
  context: number;
  enabled: boolean;
  tasks: string[];
  estimated_seconds: number | null;
  installed?: boolean;
  reference?: boolean;
  digest?: string | null;
};
type Policy = {
  reference_model: string;
  models: RegistryModel[];
  routes: Record<string, string[]>;
  minimum_confidence: number;
  sample_rate: number;
  judge_threshold: number;
  device_hour_usd: number | null;
};
type Config = { version: number; config: Policy; store_content: boolean };
type Completion = {
  request_id: string;
  answer_id: string;
  content: string;
  model: { provider?: string; id: string; digest?: string | null };
  routing: {
    tier: string;
    effective_tier: string;
    classifier_version: string;
    confidence: number | null;
    ranking_basis?: string;
    policy_version: number;
    reasons: string[];
    exclusions?: Record<string, string>;
    fallback_used: boolean;
    fallback_reason?: string | null;
    initial_model?: string;
  };
  usage?: {
    input_tokens: number | null;
    output_tokens: number | null;
    status: string;
  };
  accounting?: Accounting;
  cache_hit?: boolean;
  verification: {
    status: string;
    mode?: string;
    sampled?: boolean;
    reason?: string;
    score?: number | null;
    judge_model?: string | null;
    sample_rate_used?: number;
    adaptive_reason?: string;
  };
  latency_ms: number;
};
type Detail = {
  request_id: string;
  verification: Completion["verification"] | null;
  response: Partial<Completion>;
  correction: string | null;
  accounting: Accounting;
  attempts: {
    id: string;
    model: string;
    provider?: string;
    purpose: string;
    status: string;
    input_tokens?: number | null;
    output_tokens?: number | null;
    inference_ms: number | null;
  }[];
};
type Benchmark = {
  count: number;
  paired_count: number;
  reference_model: string;
  reduction_pct: number | null;
  quality_gap_pp: number | null;
  policies: {
    name: string;
    seconds: number;
    pass_rate: number;
    errors: number;
    p95_ms: number;
  }[];
  manifest: Record<string, unknown>;
};

async function api<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch("/api/v1/" + path, {
    ...options,
    cache: "no-store",
  });
  const data = await response.json();
  if (!response.ok)
    throw new Error(data.error?.message || "The request failed.");
  return data;
}

function pretty(value: string) {
  return value.replaceAll("_", " ");
}
function pct(value?: number | null) {
  return value == null ? "—" : (100 * value).toFixed(1) + "%";
}
function duration(value?: number | null) {
  return value == null
    ? "—"
    : value >= 1000
      ? (value / 1000).toFixed(2) + " s"
      : Math.round(value) + " ms";
}
function count(value?: number) {
  return value == null ? "—" : value.toLocaleString();
}
function usd(value?: number | null) {
  return value == null ? "—" : "$" + value.toFixed(value < 0.01 ? 6 : 4);
}
function saveFile(name: string, value: unknown) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function csvCell(value: unknown) {
  const text = value == null ? "" : String(value);
  return /[",\r\n]/.test(text) ? '"' + text.replaceAll('"', '""') + '"' : text;
}
function saveCsv(name: string, rows: RequestRow[]) {
  const columns = [
    "request_id",
    "created_at",
    "status",
    "task_type",
    "model",
    "tier",
    "version",
    "verification",
    "latency_ms",
  ] as const;
  const header = columns.join(",");
  const lines = rows.map((row) =>
    columns
      .map((col) =>
        col === "created_at"
          ? csvCell(new Date(row.created_at * 1000).toISOString())
          : csvCell(row[col]),
      )
      .join(","),
  );
  const url = URL.createObjectURL(
    new Blob([[header, ...lines].join("\r\n")], {
      type: "text/csv;charset=utf-8",
    }),
  );
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function Badge({ value }: { value?: string | null }) {
  return (
    <span className={"badge " + (value || "neutral")}>
      <i />
      {value ? pretty(value) : "—"}
    </span>
  );
}
function Heading({
  label,
  description,
  children,
}: {
  label: string;
  description: string;
  children?: React.ReactNode;
}) {
  return (
    <div className="heading">
      <div>
        <h1>{label}</h1>
        <p>{description}</p>
      </div>
      {children && <div className="actions">{children}</div>}
    </div>
  );
}
function Bars({
  values,
  total,
  empty,
}: {
  values: Record<string, number>;
  total: number;
  empty: string;
}) {
  const items = Object.entries(values).sort((a, b) => b[1] - a[1]);
  if (!items.length)
    return (
      <div className="empty chart-empty">
        <Activity size={22} />
        <span>{empty}</span>
      </div>
    );
  return (
    <div className="bars">
      {items.map(([key, value], index) => (
        <div key={key} className="bar">
          <div>
            <span>{pretty(key)}</span>
            <strong>{value.toLocaleString()}</strong>
          </div>
          <div className="track">
            <div
              className={"fill tone" + (index % 4)}
              style={{ width: (100 * value) / Math.max(1, total) + "%" }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}
function RequestTable({
  rows,
  select,
}: {
  rows: RequestRow[];
  select: (id: string) => void;
}) {
  return rows.length ? (
    <div className="table-scroll">
      <table>
        <thead>
          <tr>
            <th>Request</th>
            <th>Task</th>
            <th>Model</th>
            <th>Tier</th>
            <th>Verification</th>
            <th>Latency</th>
            <th>Time</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.request_id}>
              <td>
                <button
                  className="text-link mono"
                  onClick={() => select(row.request_id)}
                >
                  {row.request_id.slice(0, 8)} <ArrowUpRight size={12} />
                </button>
                <small>{pretty(row.status)}</small>
              </td>
              <td>{row.task_type}</td>
              <td className="mono">{row.model ?? "—"}</td>
              <td>{row.tier ?? "—"}</td>
              <td>
                <Badge value={row.verification} />
              </td>
              <td>{duration(row.latency_ms)}</td>
              <td>
                {new Date(row.created_at * 1000).toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                })}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  ) : (
    <div className="empty">
      <ScanLine size={22} />
      <span>No requests in this view.</span>
    </div>
  );
}

export default function Page() {
  const [view, setView] = useState<View>("Overview");
  const [stats, setStats] = useState<Stats>();
  const [rows, setRows] = useState<RequestRow[]>([]);
  const [registry, setRegistry] = useState<{
    provider: string;
    online: boolean;
    models: RegistryModel[];
  }>();
  const [config, setConfig] = useState<Config>();
  const [report, setReport] = useState<Benchmark | null>(null);
  const [benchmarkPolicy, setBenchmarkPolicy] = useState("Static routing");
  const [error, setError] = useState("");
  const [detailId, setDetailId] = useState("");
  const [taskFilter, setTaskFilter] = useState("");
  const [qualityMode, setQualityMode] = useState("all");
  const [period, setPeriod] = useState("all");
  const [modelFilter, setModelFilter] = useState("");
  const [modeFilter, setModeFilter] = useState("");
  const [versionFilter, setVersionFilter] = useState("");
  const [searchQuery, setSearchQuery] = useState("");
  const [menu, setMenu] = useState(false);
  const [loading, setLoading] = useState(true);
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    const current = document.documentElement.dataset.theme;
    setTheme(current === "dark" ? "dark" : "light");
    setMounted(true);
  }, []);

  const toggleTheme = () => {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem("autopilot-theme", next);
    } catch {
      // Ignore storage errors (e.g. private browsing restrictions).
    }
  };

  const refresh = useCallback(async () => {
    const filter = new URLSearchParams();
    if (view === "Request log") {
      if (taskFilter) filter.set("task", taskFilter);
      if (modelFilter) filter.set("model", modelFilter);
      if (modeFilter) filter.set("mode", modeFilter);
      if (versionFilter) filter.set("version", versionFilter);
    }
    if (period !== "all")
      filter.set(
        "start",
        new Date(Date.now() - Number(period) * 3600000).toISOString(),
      );
    const results = await Promise.allSettled([
      api<Stats>("stats?" + filter),
      api<{ requests: RequestRow[] }>("requests?limit=80&" + filter),
      api<{ provider: string; online: boolean; models: RegistryModel[] }>("models"),
      api<Config>("routing-config"),
      api<{ report: Benchmark | null }>("benchmark"),
    ] as const);
    const [metric, list, models, policy, bench] = results;
    if (metric.status === "fulfilled") setStats(metric.value);
    if (list.status === "fulfilled") setRows(list.value.requests);
    if (models.status === "fulfilled") setRegistry(models.value);
    if (policy.status === "fulfilled") setConfig(policy.value);
    if (bench.status === "fulfilled") setReport(bench.value.report);
    const failed = results.find((result) => result.status === "rejected");
    setError(failed?.reason?.message ?? "");
    setLoading(false);
  }, [taskFilter, period, modelFilter, modeFilter, versionFilter, view]);

  useEffect(() => {
    void refresh();
  }, [refresh]);
  const navigate = (target: View) => {
    setView(target);
    setMenu(false);
  };
  const baseline = report?.policies.find(
    (item) => item.name === "Always reference",
  );
  const testedPolicy = report?.policies.find(
    (item) => item.name === benchmarkPolicy,
  );
  const reduction =
    baseline?.seconds && testedPolicy
      ? (100 * (baseline.seconds - testedPolicy.seconds)) / baseline.seconds
      : null;
  const passGap =
    baseline && testedPolicy
      ? 100 * (testedPolicy.pass_rate - baseline.pass_rate)
      : null;
  const q = searchQuery.trim().toLowerCase();
  const filteredRows =
    view === "Request log" && q
      ? rows.filter((row) =>
          [row.request_id, row.task_type, row.model, row.tier, row.verification]
            .filter(Boolean)
            .some((val) => String(val).toLowerCase().includes(q)),
        )
      : rows;
  const trendRows = [...rows]
    .filter((row) => row.latency_ms != null)
    .slice(0, 12)
    .reverse();
  const trendMax = Math.max(1, ...trendRows.map((row) => row.latency_ms ?? 0));
  const qualityCounts =
    qualityMode === "all"
      ? (stats?.verification ?? {})
      : (stats?.quality_by_mode?.[qualityMode] ?? {});
  const qualityTotal = Object.values(qualityCounts).reduce(
    (total, value) => total + value,
    0,
  );
  const ready = registry?.models.filter(
    (model) => model.enabled && model.installed,
  ).length;
  const policy = config?.version;
  return (
    <MotionConfig reducedMotion="user">
      <div className="fx-backdrop" aria-hidden="true">
        <div className="fx-grid" />
        <div className="fx-orb a" />
        <div className="fx-orb b" />
        <div className="fx-orb c" />
      </div>
      <div className="shell">
      <aside className={menu ? "sidebar opened" : "sidebar"}>
        <div className="brand">
          <div className="brand-mark">
            <Zap size={21} fill="currentColor" />
          </div>
          <div>
            Autopilot<span>LLM ROUTING</span>
          </div>
        </div>
        <nav aria-label="Workspace">
          <div className="nav-label">WORKSPACE</div>
          {nav.map(({ name, icon: Icon }) => (
            <button
              key={name}
              aria-current={view === name ? "page" : undefined}
              className={view === name ? "active" : ""}
              onClick={() => navigate(name)}
            >
              {view === name && (
                <motion.span
                  layoutId="nav-pill"
                  className="nav-pill"
                  transition={{ type: "spring", stiffness: 420, damping: 32 }}
                />
              )}
              <Icon size={17} />
              <span>{name}</span>
              {view === name && (
                <ChevronRight size={14} className="nav-caret" />
              )}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="local-box">
            <div>
              <Database size={15} /> Local workspace
            </div>
            <span>
              <i className={registry?.online ? "online" : ""} />
              {registry?.provider === "openai" ? "OpenAI" : "Ollama"}{" "}
              {registry?.online ? "connected" : "unavailable"}
            </span>
          </div>
          <a href="http://127.0.0.1:8000/docs" target="_blank" rel="noreferrer">
            <CircleHelp size={16} /> API documentation{" "}
            <ArrowUpRight size={13} />
          </a>
        </div>
      </aside>
      <div className="body">
        <header className="topbar">
          <div className="crumb">
            <button
              className="icon mobile"
              aria-label="Toggle menu"
              onClick={() => setMenu(!menu)}
            >
              <Menu size={20} />
            </button>
            <span>Workspace</span>
            <ChevronRight size={14} />
            <strong>{view}</strong>
          </div>
          <div className="top-meta">
            <span>
              <i /> Local mode
            </span>
            <span className="policy">Policy v{policy ?? "—"}</span>
            <button
              type="button"
              className="theme-toggle"
              onClick={toggleTheme}
              aria-label={
                mounted
                  ? theme === "dark"
                    ? "Switch to light theme"
                    : "Switch to dark theme"
                  : "Toggle theme"
              }
              title={
                mounted
                  ? theme === "dark"
                    ? "Light mode"
                    : "Dark mode"
                  : "Toggle theme"
              }
            >
              {mounted && theme === "dark" ? (
                <Sun size={15} />
              ) : (
                <Moon size={15} />
              )}
              <span className="theme-label">
                {mounted && theme === "dark" ? "Light" : "Dark"}
              </span>
            </button>
          </div>
        </header>
        <main>
          {error && (
            <div className="notice error" role="alert">
              {error}{" "}
              <button className="text-link" onClick={() => void refresh()}>
                Retry
              </button>
            </div>
          )}
          {loading && (
            <div className="notice" role="status">
              Connecting to the routing API…
            </div>
          )}
          <AnimatePresence mode="wait">
          <motion.div
            key={view}
            initial={{ opacity: 0, y: 18, filter: "blur(6px)" }}
            animate={{ opacity: 1, y: 0, filter: "blur(0px)" }}
            exit={{ opacity: 0, y: -12, filter: "blur(4px)" }}
            transition={{ duration: 0.28, ease: [0.22, 1, 0.36, 1] }}
          >
          {view === "Overview" && (
            <>
              <Heading
                label="Routing overview"
                description="Track inference, model selection, and response quality."
              >
                <select
                  aria-label="Time range"
                  value={period}
                  onChange={(e) => setPeriod(e.target.value)}
                >
                  <option value="all">All time</option>
                  <option value="24">Last 24 hours</option>
                  <option value="168">Last 7 days</option>
                </select>
                <button
                  className="primary"
                  onClick={() => navigate("Playground")}
                >
                  <Zap size={15} /> New request
                </button>
              </Heading>
              <div className="metric-grid">
                {[
                  {
                    name: "Total requests",
                    value: count(stats?.total),
                    hint: count(stats?.successful) + " completed",
                    icon: Activity,
                  },
                  {
                    name: "Inference time",
                    value: duration(stats?.accounting.inference_ms),
                    hint: count(stats?.accounting.attempts) + " model calls",
                    icon: Clock3,
                  },
                  {
                    name: "Verification pass rate",
                    value: pct(stats?.pass_rate),
                    hint: count(stats?.evaluated) + " evaluated responses",
                    icon: ScanLine,
                  },
                  {
                    name: "p95 latency",
                    value: duration(stats?.p95_ms),
                    hint: duration(stats?.p50_ms) + " median latency",
                    icon: Gauge,
                  },
                ].map(({ name, value, hint, icon: Icon }) => (
                  <article className="card metric" key={name}>
                    <div>
                      <span>{name}</span>
                      <Icon size={17} />
                    </div>
                    <strong>{value}</strong>
                    <small>{hint}</small>
                  </article>
                ))}
              </div>
              <div className="chart-grid">
                <section className="card panel">
                  <div className="panel-heading">
                    <div>
                      <h2>Model distribution</h2>
                      <p>Models that served completed requests</p>
                    </div>
                    <GitFork size={19} />
                  </div>
                  <Bars
                    values={stats?.models ?? {}}
                    total={stats?.successful ?? 0}
                    empty="Run a request to see model distribution."
                  />
                </section>
                <section className="card panel">
                  <div className="panel-heading">
                    <div>
                      <h2>Quality checks</h2>
                      <p>
                        {qualityMode === "all"
                          ? pct(stats?.coverage) + " verification coverage"
                          : count(qualityTotal) + " requests in this mode"}
                      </p>
                    </div>
                    <select
                      aria-label="Quality cohort"
                      value={qualityMode}
                      onChange={(event) => setQualityMode(event.target.value)}
                    >
                      <option value="all">All modes</option>
                      <option value="strict">Strict</option>
                      <option value="background">Background</option>
                    </select>
                  </div>
                  <Bars
                    values={qualityCounts}
                    total={qualityTotal}
                    empty="Verification results will appear here."
                  />
                </section>
              </div>
              {trendRows.length > 0 && (
                <section className="card panel trend-panel">
                  <div className="panel-heading">
                    <div>
                      <h2>Recent latency trend</h2>
                      <p>
                        Last {trendRows.length} completed requests (peak{" "}
                        {duration(trendMax)})
                      </p>
                    </div>
                    <ChartNoAxesColumnIncreasing size={19} />
                  </div>
                  <div className="trend-bars" role="list" aria-label="Recent request latencies">
                    {trendRows.map((row) => (
                      <button
                        key={row.request_id}
                        type="button"
                        className="trend-col"
                        title={
                          row.request_id.slice(0, 8) +
                          " · " +
                          (row.model ?? "—") +
                          " · " +
                          duration(row.latency_ms)
                        }
                        onClick={() => setDetailId(row.request_id)}
                      >
                        <div className="trend-track">
                          <div
                            className="trend-fill"
                            style={{
                              height:
                                Math.max(
                                  6,
                                  (100 * (row.latency_ms ?? 0)) / trendMax,
                                ) + "%",
                            }}
                          />
                        </div>
                        <small>{duration(row.latency_ms)}</small>
                      </button>
                    ))}
                  </div>
                </section>
              )}
              {report && (
                <section className="card panel benchmark-strip">
                  <div>
                    <h2>{benchmarkPolicy} benchmark</h2>
                    <p>
                      {report.count} held-out prompts against{" "}
                      {report.reference_model}
                    </p>
                  </div>
                  <div>
                    <strong>
                      {reduction == null ? "—" : reduction.toFixed(1) + "%"}
                    </strong>
                    <small>Inference time reduction</small>
                  </div>
                  <div>
                    <strong>
                      {passGap == null ? "—" : passGap.toFixed(1) + " pp"}
                    </strong>
                    <small>Exact pass rate gap</small>
                  </div>
                  <button
                    className="secondary"
                    onClick={() => navigate("Benchmarks")}
                  >
                    View results <ArrowRight size={14} />
                  </button>
                </section>
              )}
              <section className="card table-card">
                <div className="panel-heading">
                  <div>
                    <h2>Recent requests</h2>
                    <p>
                      Inspect decisions, model calls, and verification results
                    </p>
                  </div>
                  <button
                    className="secondary"
                    onClick={() => navigate("Request log")}
                  >
                    View log <ArrowRight size={14} />
                  </button>
                </div>
                <RequestTable
                  rows={filteredRows.slice(0, 6)}
                  select={setDetailId}
                />
              </section>
              <div className="footnote">
                <i className={registry?.online ? "online" : ""} /> {ready ?? 0}{" "}
                models ready <span>·</span> {stats?.fallbacks ?? 0} fallbacks{" "}
                <span>·</span> {stats?.corrections ?? 0} strict corrections{" "}
                <span>·</span> {stats?.background_failures ?? 0} background
                failures
                <button className="text-link" onClick={() => void refresh()}>
                  <RefreshCw size={13} /> Refresh
                </button>
              </div>
            </>
          )}
          {view === "Test chatbot" && (
            <TestChatbot
              config={config}
              select={setDetailId}
              refresh={refresh}
            />
          )}
          {view === "Playground" && (
            <Playground
              config={config}
              select={setDetailId}
              refresh={refresh}
            />
          )}
          {view === "Request log" && (
            <>
              <Heading
                label="Request log"
                description="Inspect routing decisions and every inference attempt."
              >
                <button
                  className="secondary"
                  disabled={!filteredRows.length}
                  onClick={() => saveCsv("autopilot-audit.csv", filteredRows)}
                >
                  <ArrowDownToLine size={15} /> Export CSV
                </button>
                <button
                  className="secondary"
                  onClick={() => saveFile("autopilot-audit.json", filteredRows)}
                >
                  <ArrowDownToLine size={15} /> Export JSON
                </button>
              </Heading>
              <div className="filter-row">
                <select
                  aria-label="Task filter"
                  value={taskFilter}
                  onChange={(e) => setTaskFilter(e.target.value)}
                >
                  <option value="">All tasks</option>
                  {tasks.map((task) => (
                    <option key={task}>{task}</option>
                  ))}
                </select>
                <select
                  aria-label="Model filter"
                  value={modelFilter}
                  onChange={(e) => setModelFilter(e.target.value)}
                >
                  <option value="">All models</option>
                  {registry?.models.map((m) => (
                    <option key={m.id}>{m.id}</option>
                  ))}
                </select>
                <select
                  aria-label="Verification mode filter"
                  value={modeFilter}
                  onChange={(e) => setModeFilter(e.target.value)}
                >
                  <option value="">All modes</option>
                  {["strict", "background", "off"].map((mode) => (
                    <option key={mode}>{mode}</option>
                  ))}
                </select>
                <input
                  aria-label="Policy version filter"
                  type="number"
                  min={1}
                  placeholder="Policy version"
                  value={versionFilter}
                  onChange={(e) => setVersionFilter(e.target.value)}
                />
                <input
                  aria-label="Search requests"
                  type="search"
                  className="search-input"
                  placeholder="Search ID, model, task…"
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                />
                <button className="secondary" onClick={() => void refresh()}>
                  <RefreshCw size={15} /> Refresh
                </button>
              </div>
              <section className="card table-card">
                <RequestTable rows={filteredRows} select={setDetailId} />
              </section>
            </>
          )}
          {view === "Models" && (
            <>
              <Heading
                label="Model registry"
                description="Inspect model availability, context limits, and the active reference model."
              >
                <button className="secondary" onClick={() => void refresh()}>
                  <RefreshCw size={15} /> Refresh
                </button>
              </Heading>
              <div className="model-grid">
                {registry?.models.map((model) => (
                  <article className="card model-card" key={model.id}>
                    <div className="model-top">
                      <Layers3 size={24} />
                      <Badge
                        value={
                          !model.enabled
                            ? "disabled"
                            : model.installed
                              ? "ready"
                              : "missing"
                        }
                      />
                    </div>
                    <h2>{model.id}</h2>
                    <p>
                      {model.reference
                        ? "Quality reference"
                        : "Routing candidate"}
                    </p>
                    <dl>
                      <div>
                        <dt>Context budget</dt>
                        <dd>{model.context.toLocaleString()} tokens</dd>
                      </div>
                      <div>
                        <dt>Priority rank</dt>
                        <dd>{model.rank}</dd>
                      </div>
                      <div>
                        <dt>Measured estimate</dt>
                        <dd>
                          {model.estimated_seconds == null
                            ? "—"
                            : model.estimated_seconds.toFixed(2) + " s"}
                        </dd>
                      </div>
                      <div>
                        <dt>Digest</dt>
                        <dd className="mono">
                          {model.digest?.slice(0, 12) ?? "—"}
                        </dd>
                      </div>
                    </dl>
                    <div className="chips">
                      {model.tasks.map((task) => (
                        <span key={task}>{task}</span>
                      ))}
                    </div>
                  </article>
                ))}
              </div>
            </>
          )}
          {view === "Routing policy" && config && (
            <PolicyEditor
              key={config.version}
              config={config}
              saved={(next) => {
                setConfig(next);
                void refresh();
              }}
              reload={refresh}
            />
          )}
          {view === "Benchmarks" && (
            <>
              <Heading
                label="Benchmarks"
                description="Compare the measured routing policy against an always-reference run."
              >
                {report && (
                  <>
                    <select
                      aria-label="Benchmark policy"
                      value={benchmarkPolicy}
                      onChange={(event) =>
                        setBenchmarkPolicy(event.target.value)
                      }
                    >
                      <option>Static routing</option>
                      <option>ML routing</option>
                    </select>
                    <button
                      className="secondary"
                      onClick={() =>
                        saveFile("autopilot-benchmark.json", report)
                      }
                    >
                      <ArrowDownToLine size={15} /> Export report
                    </button>
                  </>
                )}
              </Heading>
              {report ? (
                <>
                  <div className="metric-grid">
                    {[
                      ["Prompts", count(report.count)],
                      ["Paired results", count(report.paired_count)],
                      [
                        "Inference time reduction",
                        reduction == null ? "—" : reduction.toFixed(1) + "%",
                      ],
                      [
                        "Exact pass rate gap",
                        passGap == null ? "—" : passGap.toFixed(1) + " pp",
                      ],
                    ].map(([label, value]) => (
                      <article className="card metric" key={label}>
                        <div>
                          <span>{label}</span>
                          <ChartNoAxesColumnIncreasing size={16} />
                        </div>
                        <strong>{value}</strong>
                      </article>
                    ))}
                  </div>
                  <section className="card table-card">
                    <div className="panel-heading">
                      <div>
                        <h2>Policy comparison</h2>
                        <p>Reference {report.reference_model}</p>
                      </div>
                    </div>
                    <div className="table-scroll">
                      <table>
                        <thead>
                          <tr>
                            <th>Policy</th>
                            <th>Inference time</th>
                            <th>Pass rate</th>
                            <th>Errors</th>
                            <th>p95</th>
                          </tr>
                        </thead>
                        <tbody>
                          {report.policies.map((item) => (
                            <tr key={item.name}>
                              <td>{item.name}</td>
                              <td>{duration(item.seconds * 1000)}</td>
                              <td>{pct(item.pass_rate)}</td>
                              <td>{item.errors}</td>
                              <td>{duration(item.p95_ms)}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </section>
                </>
              ) : (
                <section className="card empty">
                  <FlaskConical size={25} />
                  No benchmark report has been generated.
                </section>
              )}
              {stats && (
                <section className="card panel accounting">
                  <div className="panel-heading">
                    <div>
                      <h2>Live accounting</h2>
                      <p>
                        {stats.accounting.complete
                          ? "Accounting complete"
                          : "Accounting is incomplete"}
                      </p>
                    </div>
                  </div>
                  <dl>
                    <div>
                      <dt>Provider charges</dt>
                      <dd>
                        {stats.accounting.provider_charge_usd == null
                          ? "Not calculated"
                          : "$" + stats.accounting.provider_charge_usd.toFixed(2)}
                      </dd>
                    </div>
                    <div>
                      <dt>Modeled local cost</dt>
                      <dd>
                        {stats.accounting.modeled_cost_usd == null
                          ? "—"
                          : "$" + stats.accounting.modeled_cost_usd.toFixed(5)}
                      </dd>
                    </div>
                    <div>
                      <dt>Calls with unknown usage</dt>
                      <dd>{stats.accounting.unknown_usage}</dd>
                    </div>
                  </dl>
                </section>
              )}
            </>
          )}
          </motion.div>
          </AnimatePresence>
        </main>
      </div>
      <AnimatePresence>
        {detailId && <Audit key={detailId} id={detailId} close={() => setDetailId("")} />}
      </AnimatePresence>
    </div>
    </MotionConfig>
  );
}

const examples: Record<string, { prompt: string; options?: string }> = {
  extraction: {
    prompt:
      "Extract the city and travel date from this note: Maya arrives in Lisbon on May 17.",
    options: "city, date",
  },
  classification: {
    prompt:
      "Classify this support ticket: I was charged twice for the same subscription.",
    options: "billing, technical, account",
  },
  qa: {
    prompt:
      "Source: The community library closes at 6 p.m. on weekdays. What time does it close on Tuesday?",
  },
  summarization: {
    prompt:
      "Summarize in one sentence: The library is extending its weekend hours in July. It will open at 9 a.m. and close at 7 p.m. The change is intended to help students prepare for summer exams.",
  },
  reasoning: {
    prompt:
      "A store discounts a $120 item by 25%, then applies an 8% sales tax. Calculate the final price and show the two steps.",
  },
  creative: {
    prompt:
      "Write a four-line poem about the first morning in a new city. Include the words lantern and rain.",
  },
};

function Playground({
  config,
  select,
  refresh,
}: {
  config?: Config;
  select: (id: string) => void;
  refresh: () => Promise<void>;
}) {
  const [task, setTask] = useState("extraction");
  const [prompt, setPrompt] = useState(examples.extraction.prompt);
  const [options, setOptions] = useState(examples.extraction.options || "");
  const [mode, setMode] = useState("strict");
  const [tokens, setTokens] = useState(128);
  const [result, setResult] = useState<Completion>();
  const [error, setError] = useState("");
  const [waiting, setWaiting] = useState(false);
  async function run(event: React.FormEvent) {
    event.preventDefault();
    setResult(undefined);
    setError("");
    setWaiting(true);
    const list = options
      .split(",")
      .map((value) => value.trim())
      .filter(Boolean);
    try {
      setResult(
        await api<Completion>("completions", {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "Idempotency-Key": crypto.randomUUID(),
          },
          body: JSON.stringify({
            prompt,
            task_type: task,
            verification_mode: mode,
            max_output_tokens: tokens,
            ...(task === "extraction" ? { required_fields: list } : {}),
            ...(task === "classification" ? { labels: list } : {}),
          }),
        }),
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setWaiting(false);
      void refresh();
    }
  }
  function sample(next: string) {
    setTask(next);
    setPrompt(examples[next].prompt);
    setOptions(examples[next].options || "");
  }
  return (
    <>
      <Heading
        label="Routing playground"
        description="Try a real request and inspect the model decision."
      />
      <div className="chart-grid playground">
        <form className="card panel form" onSubmit={run}>
          <div className="panel-heading">
            <div>
              <h2>Request</h2>
            </div>
            <Terminal size={18} />
          </div>
          <label>
            Task type
            <select value={task} onChange={(e) => sample(e.target.value)}>
              {tasks.map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </label>
          <label>
            Prompt
            <textarea
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              rows={6}
              required
            />
          </label>
          {["extraction", "classification"].includes(task) && (
            <label>
              {task === "extraction" ? "Required fields" : "Allowed labels"}
              <input
                value={options}
                onChange={(e) => setOptions(e.target.value)}
                required
              />
              <small>Separate values with commas.</small>
            </label>
          )}
          <div className="form-grid">
            <label>
              Verification
              <select value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="strict">Strict</option>
                <option value="background" disabled={!config?.store_content}>
                  Background
                </option>
                <option value="off">Off</option>
              </select>
            </label>
            <label>
              Max output tokens
              <input
                type="number"
                min={1}
                max={2048}
                value={tokens}
                onChange={(e) => setTokens(Number(e.target.value))}
                required
              />
            </label>
          </div>
          <button className="primary" disabled={waiting}>
            <Zap size={15} />
            {waiting ? "Running…" : "Run request"}
          </button>
        </form>
        <section className="card panel">
          <div className="panel-heading">
            <div>
              <h2>Response</h2>
            </div>
            <Activity size={19} />
          </div>
          {error && (
            <div className="notice error" role="alert">
              {error}
            </div>
          )}
          {waiting && (
            <div role="status" className="empty">
              <RefreshCw size={22} className="spin" />
              Waiting for inference…
            </div>
          )}
          {!result && !waiting && !error && (
            <div className="empty">
              <Terminal size={22} />
              Run a request to see its response.
            </div>
          )}
          {result && (
            <div className="result">
              <div className="result-title">
                <strong className="mono">{result.model.id}</strong>
                <Badge value={result.verification.status} />
              </div>
              <pre>{result.content}</pre>
              <dl>
                <div>
                  <dt>Complexity</dt>
                  <dd>{result.routing.tier}</dd>
                </div>
                <div>
                  <dt>Latency</dt>
                  <dd>{duration(result.latency_ms)}</dd>
                </div>
                <div>
                  <dt>Routing basis</dt>
                  <dd>{result.routing.reasons.map(pretty).join(", ")}</dd>
                </div>
              </dl>
              <button
                className="secondary"
                onClick={() => select(result.request_id)}
              >
                Inspect request <ArrowUpRight size={14} />
              </button>
            </div>
          )}
        </section>
      </div>
    </>
  );
}

function PolicyEditor({
  config,
  saved,
  reload,
}: {
  config: Config;
  saved: (next: Config) => void;
  reload: () => Promise<void>;
}) {
  const [draft, setDraft] = useState(JSON.stringify(config.config, null, 2));
  const [versions, setVersions] = useState<
    { version: number; config: Policy }[]
  >([]);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [shadowBusy, setShadowBusy] = useState(false);
  const [shadowReport, setShadowReport] = useState<{
    evaluated_count: number;
    changed_count: number;
    by_actual_model: Record<string, number>;
    by_candidate_model: Record<string, number>;
    items: {
      request_id: string;
      task_type: string;
      tier: string;
      actual_model: string | null;
      candidate_model: string | null;
      changed: boolean;
      source: string;
    }[];
  }>();
  async function runShadowReplay() {
    setShadowBusy(true);
    setStatus("");
    try {
      const report = await api<NonNullable<typeof shadowReport>>("shadow/replay", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ candidate_config: JSON.parse(draft), limit: 25 }),
      });
      setShadowReport(report);
    } catch (e) {
      setStatus((e as Error).message);
    } finally {
      setShadowBusy(false);
    }
  }
  useEffect(() => {
    api<typeof versions>("routing-config/versions")
      .then(setVersions)
      .catch((e: Error) => setStatus(e.message));
  }, []);
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setStatus("");
    try {
      const next = await api<Config>("routing-config", {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          expected_version: config.version,
          config: JSON.parse(draft),
        }),
      });
      saved(next);
    } catch (e) {
      setStatus((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <>
      <Heading
        label="Routing policy"
        description={
          "Editing active policy v" +
          config.version +
          ". Changes apply to new requests."
        }
      />
      <form className="card panel form" onSubmit={submit}>
        <div className="panel-heading">
          <div>
            <h2>Policy configuration</h2>
            <p>
              Set model preferences, task eligibility, and verification
              thresholds.
            </p>
          </div>
          <SlidersHorizontal size={19} />
        </div>
        <label>
          Load saved version
          <select
            defaultValue=""
            onChange={(e) => {
              const loaded = versions.find(
                (item) => item.version === Number(e.target.value),
              );
              if (loaded) setDraft(JSON.stringify(loaded.config, null, 2));
            }}
          >
            <option value="" disabled>
              Choose a version
            </option>
            {versions.map((item) => (
              <option key={item.version} value={item.version}>
                Version {item.version}
              </option>
            ))}
          </select>
        </label>
        <label>
          Policy JSON
          <small>
            Supports optional <code className="mono">judge_model</code>,{" "}
            <code className="mono">adaptive_sampling</code> (
            <code className="mono">adaptive_min_rate</code> /{" "}
            <code className="mono">adaptive_max_rate</code>), per-model{" "}
            <code className="mono">provider</code>, and{" "}
            <code className="mono">input_usd_per_million</code> /{" "}
            <code className="mono">output_usd_per_million</code>.
          </small>
          <textarea
            className="mono"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            spellCheck={false}
            rows={21}
            required
          />
        </label>
        {status && (
          <div className="notice error" role="alert">
            {status}
          </div>
        )}
        <div className="actions">
          <button className="primary" disabled={busy}>
            {busy ? "Saving…" : "Save policy"}
          </button>
          <button
            type="button"
            className="secondary"
            disabled={shadowBusy}
            onClick={() => void runShadowReplay()}
          >
            <FlaskConical size={14} />{" "}
            {shadowBusy ? "Replaying…" : "Shadow replay (dry run)"}
          </button>
          <button
            type="button"
            className="secondary"
            onClick={() => {
              setDraft(JSON.stringify(config.config, null, 2));
              void reload();
            }}
          >
            Reload active version
          </button>
        </div>
      </form>
      {shadowReport && (
        <section className="card panel table-card" style={{ marginTop: 16 }}>
          <div className="panel-heading">
            <div>
              <h2>Shadow replay results</h2>
              <p>
                {shadowReport.evaluated_count} requests evaluated ·{" "}
                {shadowReport.changed_count} would route to a different model
              </p>
            </div>
            <button
              type="button"
              className="icon"
              aria-label="Close shadow replay"
              onClick={() => setShadowReport(undefined)}
            >
              <X size={16} />
            </button>
          </div>
          {shadowReport.items.length > 0 ? (
            <div className="table-scroll">
              <table>
                <thead>
                  <tr>
                    <th>Request</th>
                    <th>Task</th>
                    <th>Tier</th>
                    <th>Actual model</th>
                    <th>Candidate model</th>
                    <th>Changed</th>
                    <th>Source</th>
                  </tr>
                </thead>
                <tbody>
                  {shadowReport.items.map((item) => (
                    <tr key={item.request_id}>
                      <td className="mono">{item.request_id.slice(0, 8)}</td>
                      <td>{item.task_type}</td>
                      <td>{item.tier}</td>
                      <td className="mono">{item.actual_model ?? "—"}</td>
                      <td className="mono">{item.candidate_model ?? "—"}</td>
                      <td>
                        <Badge value={item.changed ? "pending" : "passed"} />
                      </td>
                      <td>{pretty(item.source)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="empty">No completed requests yet to replay.</div>
          )}
        </section>
      )}
    </>
  );
}

function Audit({ id, close }: { id: string; close: () => void }) {
  const [detail, setDetail] = useState<Detail>();
  const [error, setError] = useState("");
  const [reviewer, setReviewer] = useState("");
  const [tier, setTier] = useState("simple");
  const [reason, setReason] = useState("");
  const [feedback, setFeedback] = useState("");
  const [copied, setCopied] = useState<"" | "id" | "content">("");
  async function copyText(kind: "id" | "content", text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(kind);
      setTimeout(() => setCopied((prev) => (prev === kind ? "" : prev)), 1500);
    } catch {
      // Clipboard API unavailable in restricted contexts.
    }
  }
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const data = await api<Detail>("requests/" + id);
        if (!active) return;
        setDetail(data);
        if (["pending", "running"].includes(data.verification?.status ?? ""))
          timer = setTimeout(poll, 1500);
      } catch (e) {
        if (active) setError((e as Error).message);
      }
    }
    void poll();
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [id]);
  async function review(event: React.FormEvent) {
    event.preventDefault();
    setFeedback("");
    try {
      await api("feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          request_id: id,
          reviewer,
          suggested_tier: tier,
          reason,
          approved: true,
        }),
      });
      setFeedback("Reviewed feedback saved.");
      setReason("");
    } catch (e) {
      setFeedback((e as Error).message);
    }
  }
  return (
    <motion.div
      className="overlay"
      onClick={close}
      initial={{ opacity: 0 }}
      animate={{ opacity: 1 }}
      exit={{ opacity: 0 }}
      transition={{ duration: 0.2 }}
    >
      <motion.dialog
        open
        aria-label="Request details"
        className="drawer"
        initial={{ x: "100%" }}
        animate={{ x: 0 }}
        exit={{ x: "100%" }}
        transition={{ type: "spring", stiffness: 360, damping: 34 }}
        onClick={(e) => e.stopPropagation()}
        onKeyDown={(e) => {
          if (e.key === "Escape") close();
        }}
      >
        <div className="panel-heading">
          <div>
            <h2>Request details</h2>
            <p className="mono">
              {id}{" "}
              <button
                type="button"
                className="text-link"
                aria-label="Copy request ID"
                onClick={() => void copyText("id", id)}
              >
                {copied === "id" ? <Check size={12} /> : <Copy size={12} />}
                {copied === "id" ? "Copied" : "Copy"}
              </button>
            </p>
          </div>
          <button
            autoFocus
            className="icon"
            onClick={close}
            aria-label="Close details"
          >
            <X size={20} />
          </button>
        </div>
        {error && <p className="notice error">{error}</p>}
        {!detail && !error && <p role="status">Loading request…</p>}
        {detail && (
          <>
            <div className="result-title">
              <strong>
                {detail.response.model?.id ?? "No answer"}
                {detail.response.model?.provider && (
                  <small className="muted mono" style={{ marginLeft: 8 }}>
                    {detail.response.model.provider}
                  </small>
                )}
              </strong>
              <div className="actions">
                {detail.response.cache_hit && (
                  <span className="badge ready">
                    <i /> cache hit
                  </span>
                )}
                <Badge value={detail.verification?.status} />
              </div>
            </div>
            {detail.verification?.reason && (
              <p className="muted">{pretty(detail.verification.reason)}</p>
            )}
            {(detail.verification?.judge_model ||
              detail.verification?.adaptive_reason) && (
              <p className="muted">
                {detail.verification?.judge_model &&
                  `Judge: ${detail.verification.judge_model}`}
                {detail.verification?.judge_model &&
                  detail.verification?.adaptive_reason &&
                  " · "}
                {detail.verification?.adaptive_reason &&
                  `Sampling: ${pretty(detail.verification.adaptive_reason)} (${pct(
                    detail.verification.sample_rate_used,
                  )})`}
              </p>
            )}
            {detail.response.content && (
              <>
                <div className="result-title" style={{ marginTop: 12 }}>
                  <h3>Response</h3>
                  <button
                    type="button"
                    className="text-link"
                    aria-label="Copy response content"
                    onClick={() =>
                      void copyText("content", detail.response.content || "")
                    }
                  >
                    {copied === "content" ? (
                      <Check size={12} />
                    ) : (
                      <Copy size={12} />
                    )}
                    {copied === "content" ? "Copied" : "Copy"}
                  </button>
                </div>
                <pre>{detail.response.content}</pre>
              </>
            )}
            {detail.correction && (
              <>
                <h3>Suggested correction</h3>
                <pre>{detail.correction}</pre>
              </>
            )}
            {detail.response.routing && (
              <>
                <h3>Routing decision</h3>
                <dl>
                  <div>
                    <dt>Policy version</dt>
                    <dd>{detail.response.routing.policy_version}</dd>
                  </div>
                  <div>
                    <dt>Classifier</dt>
                    <dd>{detail.response.routing.classifier_version}</dd>
                  </div>
                  <div>
                    <dt>Complexity</dt>
                    <dd>
                      {detail.response.routing.effective_tier} ·{" "}
                      {pct(detail.response.routing.confidence)} confidence
                    </dd>
                  </div>
                  <div>
                    <dt>Reasons</dt>
                    <dd>
                      {detail.response.routing.reasons.map(pretty).join(", ")}
                    </dd>
                  </div>
                  {detail.response.routing.fallback_reason && (
                    <div>
                      <dt>Fallback reason</dt>
                      <dd className="mono">
                        {pretty(detail.response.routing.fallback_reason)}
                      </dd>
                    </div>
                  )}
                  {detail.response.model?.digest && (
                    <div>
                      <dt>Model digest</dt>
                      <dd className="mono">
                        {detail.response.model.digest.slice(0, 16)}
                      </dd>
                    </div>
                  )}
                </dl>
              </>
            )}
            <h3>Inference attempts</h3>
            <div className="attempts">
              {detail.attempts.map((attempt) => (
                <div key={attempt.id}>
                  <span className="mono">
                    {attempt.model}
                    <small>
                      {attempt.provider ? attempt.provider + " · " : ""}
                      {pretty(attempt.purpose)} · {attempt.status}
                    </small>
                  </span>
                  <strong>{duration(attempt.inference_ms)}</strong>
                </div>
              ))}
            </div>
            <p className="muted">
              Total inference {duration(detail.accounting.inference_ms)} ·{" "}
              {detail.accounting.complete
                ? "accounting complete"
                : "accounting incomplete"}
            </p>
            <p className="muted">
              {count(detail.accounting.input_tokens)} reported input tokens ·{" "}
              {count(detail.accounting.output_tokens)} reported output tokens
              {detail.accounting.estimated_token_cost_usd != null &&
                " · " + usd(detail.accounting.estimated_token_cost_usd) + " est."}
            </p>
            <form className="form review" onSubmit={review}>
              <h3>Review routing</h3>
              <div className="form-grid">
                <label>
                  Reviewer
                  <input
                    required
                    value={reviewer}
                    onChange={(e) => setReviewer(e.target.value)}
                  />
                </label>
                <label>
                  Suggested tier
                  <select
                    value={tier}
                    onChange={(e) => setTier(e.target.value)}
                  >
                    {["simple", "moderate", "complex"].map((value) => (
                      <option key={value}>{value}</option>
                    ))}
                  </select>
                </label>
              </div>
              <label>
                Reason
                <textarea
                  required
                  minLength={3}
                  rows={3}
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                />
              </label>
              <button className="secondary">Save reviewed feedback</button>
              {feedback && (
                <div role="status" className="notice">
                  {feedback}
                </div>
              )}
            </form>
          </>
        )}
      </motion.dialog>
    </motion.div>
  );
}

type ChatMessage = {
  id: string;
  role: "user" | "assistant";
  prompt: string;
  taskType: string;
  mode: string;
  createdAt: number;
  completion?: Completion;
  detail?: Detail;
  error?: string;
  pending?: boolean;
};

const starterPrompts: { label: string; taskType: string; prompt: string }[] = [
  {
    label: "Simple QA",
    taskType: "qa",
    prompt: "What is the difference between p50 and p95 latency in one sentence?",
  },
  {
    label: "Complex reasoning",
    taskType: "reasoning",
    prompt:
      "Compare tradeoffs and derive the best strategy to optimize multi-step LLM routing with conflicting latency and accuracy constraints.",
  },
  {
    label: "Extraction",
    taskType: "extraction",
    prompt: "Order #914 from Northwind Labs dated 2026-12-10 totaling $1,250.00.",
  },
  {
    label: "Classification",
    taskType: "classification",
    prompt: "My invoice shows a duplicate charge on December 5th.",
  },
];

function TestChatbot({
  config,
  select,
  refresh,
}: {
  config?: Config;
  select: (id: string) => void;
  refresh: () => Promise<void>;
}) {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [prompt, setPrompt] = useState("");
  const [taskType, setTaskType] = useState("qa");
  const [mode, setMode] = useState("off");
  const [maxTokens, setMaxTokens] = useState(1024);
  const [images, setImages] = useState<string[]>([]);
  const [options, setOptions] = useState("order_id, vendor, total");
  const [labels, setLabels] = useState("billing, technical, account");
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});

  async function sendPrompt(override?: { taskType?: string; prompt?: string }) {
    const text = (override?.prompt ?? prompt).trim();
    const chosenTask = override?.taskType ?? taskType;
    if (!text || busy) return;

    const id = Date.now().toString(36) + Math.random().toString(36).slice(2, 6);
    const userMsg: ChatMessage = {
      id: id + "-u",
      role: "user",
      prompt: text,
      taskType: chosenTask,
      mode,
      createdAt: Date.now(),
    };
    const pendingMsg: ChatMessage = {
      id: id + "-a",
      role: "assistant",
      prompt: text,
      taskType: chosenTask,
      mode,
      createdAt: Date.now(),
      pending: true,
    };
    setMessages((prev) => [...prev, userMsg, pendingMsg]);
    if (!override) setPrompt("");
    setBusy(true);

    const history = messages
      .filter((m) => !m.pending && !m.error)
      .slice(-20)
      .map((m) => ({
        role: m.role,
        content: m.role === "user" ? m.prompt : (m.completion?.content ?? ""),
      }))
      .filter((m) => m.content.trim().length > 0);
    const payload: Record<string, unknown> = {
      prompt: text,
      history,
      images,
      task_type: chosenTask,
      verification_mode: mode,
      max_output_tokens:
        chosenTask === "reasoning"
          ? Math.max(maxTokens, 4096)
          : images.length > 0
            ? Math.max(maxTokens, 2048)
            : maxTokens,
      timeout_seconds: 120,
    };
    setImages([]);
    if (chosenTask === "extraction") {
      payload.required_fields = options
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
    }
    if (chosenTask === "classification") {
      payload.labels = labels
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
    }

    try {
      const completion = await api<Completion>("completions", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      let detail: Detail | undefined;
      try {
        detail = await api<Detail>("requests/" + completion.request_id);
      } catch {
        // Completion metadata is still shown even if detail lookup fails.
      }
      setMessages((prev) =>
        prev.map((m) =>
          m.id === pendingMsg.id
            ? { ...m, pending: false, completion, detail }
            : m,
        ),
      );
      setExpanded((prev) => ({ ...prev, [pendingMsg.id]: true }));
      void refresh();
    } catch (e) {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === pendingMsg.id
            ? { ...m, pending: false, error: (e as Error).message }
            : m,
        ),
      );
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <Heading
        label="Test chatbot"
        description="Send any prompt to evaluate routing decisions, model selection, latency, tokens, and every behind-the-scenes attempt."
      >
        <button
          type="button"
          className="secondary"
          disabled={!messages.length || busy}
          onClick={() => {
            setMessages([]);
            setExpanded({});
          }}
        >
          <Trash2 size={15} /> Clear chat
        </button>
      </Heading>

      <div className="chat-shell card">
        <div className="chat-stream" role="log" aria-live="polite">
          {!messages.length ? (
            <div className="chat-empty">
              <MessageSquare size={26} />
              <h3>Ready to test your router</h3>
              <p className="muted">
                Type any prompt below or pick a starter example to see which
                model answers, how long it takes, and why it was chosen.
              </p>
              <div className="starter-grid">
                {starterPrompts.map((item) => (
                  <button
                    key={item.label}
                    type="button"
                    className="starter-chip"
                    onClick={() => {
                      setTaskType(item.taskType);
                      void sendPrompt({
                        taskType: item.taskType,
                        prompt: item.prompt,
                      });
                    }}
                  >
                    <strong>{item.label}</strong>
                    <span>{item.prompt}</span>
                  </button>
                ))}
              </div>
            </div>
          ) : (
            messages.map((msg) => {
              if (msg.role === "user") {
                return (
                  <div key={msg.id} className="chat-row user">
                    <div className="chat-bubble user">
                      <div className="chat-bubble-head">
                        <span>You</span>
                        <span className="mono">{msg.taskType} · {msg.mode}</span>
                      </div>
                      <p>{msg.prompt}</p>
                    </div>
                  </div>
                );
              }
              const comp = msg.completion;
              const det = msg.detail;
              const acct = det?.accounting ?? comp?.accounting;
              const isOpen = !!expanded[msg.id];
              const exclusions = comp?.routing.exclusions
                ? Object.entries(comp.routing.exclusions)
                : [];
              return (
                <div key={msg.id} className="chat-row assistant">
                  <div className="chat-bubble assistant">
                    {msg.pending ? (
                      <div>
                        <div className="chat-pending">
                          <RefreshCw size={15} className="spin" />
                          <span>Running routing pipeline…</span>
                        </div>
                        <div className="pipeline-steps" aria-hidden="true">
                          <span className="pipeline-step">1. Classify</span>
                          <span className="pipeline-step">2. Select model</span>
                          <span className="pipeline-step">3. Infer</span>
                          <span className="pipeline-step">4. Verify</span>
                        </div>
                      </div>
                    ) : msg.error ? (
                      <div className="notice error" role="alert">
                        {msg.error}
                      </div>
                    ) : comp ? (
                      <>
                        <div className="chat-meta-strip">
                          <span className="meta-pill model mono">
                            <Zap size={12} /> {comp.model.id}
                          </span>
                          <span className="meta-pill">
                            tier: {comp.routing.effective_tier}
                          </span>
                          <span className="meta-pill">
                            <Clock3 size={12} /> {duration(comp.latency_ms)}
                          </span>
                          {acct && (
                            <span className="meta-pill">
                              {count(acct.input_tokens)} in /{" "}
                              {count(acct.output_tokens)} out
                            </span>
                          )}
                          {acct?.estimated_token_cost_usd != null && (
                            <span className="meta-pill">
                              {usd(acct.estimated_token_cost_usd)} est.
                            </span>
                          )}
                          {comp.cache_hit && (
                            <span className="badge ready">
                              <i /> cache hit
                            </span>
                          )}
                          <Badge
                            value={
                              det?.verification?.status ??
                              comp.verification.status
                            }
                          />
                          {comp.routing.fallback_used && (
                            <span className="badge inconclusive">
                              <i /> fallback
                              {comp.routing.fallback_reason
                                ? ` (${pretty(comp.routing.fallback_reason)})`
                                : ""}
                            </span>
                          )}
                        </div>

                        <pre className="chat-answer">{comp.content}</pre>

                        <div className="chat-actions">
                          <button
                            type="button"
                            className="text-link"
                            aria-expanded={isOpen}
                            onClick={() =>
                              setExpanded((prev) => ({
                                ...prev,
                                [msg.id]: !isOpen,
                              }))
                            }
                          >
                            <ChevronRight
                              size={14}
                              style={{
                                transform: isOpen ? "rotate(90deg)" : undefined,
                                transition: "transform 0.15s ease",
                              }}
                            />
                            {isOpen
                              ? "Hide behind the scenes"
                              : "Show behind the scenes"}
                          </button>
                          <button
                            type="button"
                            className="text-link"
                            onClick={() => select(comp.request_id)}
                          >
                            Open full audit <ArrowUpRight size={13} />
                          </button>
                        </div>

                        {isOpen && (
                          <div className="bts-panel">
                            <div className="bts-grid">
                              <div>
                                <h4>Routing decision</h4>
                                <dl>
                                  <div>
                                    <dt>Provider</dt>
                                    <dd className="mono">
                                      {comp.model.provider ?? "—"}
                                    </dd>
                                  </div>
                                  <div>
                                    <dt>Initial model</dt>
                                    <dd className="mono">
                                      {comp.routing.initial_model ??
                                        comp.model.id}
                                    </dd>
                                  </div>
                                  <div>
                                    <dt>Selected model</dt>
                                    <dd className="mono">{comp.model.id}</dd>
                                  </div>
                                  <div>
                                    <dt>Classified / effective tier</dt>
                                    <dd>
                                      {comp.routing.tier} →{" "}
                                      {comp.routing.effective_tier}
                                    </dd>
                                  </div>
                                  <div>
                                    <dt>Classifier / policy</dt>
                                    <dd className="mono">
                                      {comp.routing.classifier_version} · v
                                      {comp.routing.policy_version}
                                    </dd>
                                  </div>
                                  <div>
                                    <dt>Confidence</dt>
                                    <dd>{pct(comp.routing.confidence)}</dd>
                                  </div>
                                  <div>
                                    <dt>Ranking basis</dt>
                                    <dd>
                                      {comp.routing.ranking_basis
                                        ? pretty(comp.routing.ranking_basis)
                                        : "—"}
                                    </dd>
                                  </div>
                                  <div>
                                    <dt>Reasons</dt>
                                    <dd>
                                      {comp.routing.reasons
                                        .map(pretty)
                                        .join(", ")}
                                    </dd>
                                  </div>
                                  {exclusions.length > 0 && (
                                    <div>
                                      <dt>Excluded models</dt>
                                      <dd className="mono">
                                        {exclusions
                                          .map(
                                            ([id, why]) =>
                                              `${id} (${pretty(why)})`,
                                          )
                                          .join(", ")}
                                      </dd>
                                    </div>
                                  )}
                                </dl>
                              </div>
                              <div>
                                <h4>Timing & attempts</h4>
                                <dl>
                                  <div>
                                    <dt>End-to-end latency</dt>
                                    <dd>{duration(comp.latency_ms)}</dd>
                                  </div>
                                  <div>
                                    <dt>Total inference time</dt>
                                    <dd>{duration(acct?.inference_ms)}</dd>
                                  </div>
                                  <div>
                                    <dt>Total attempts</dt>
                                    <dd>{count(acct?.attempts)}</dd>
                                  </div>
                                  <div>
                                    <dt>Verification</dt>
                                    <dd>
                                      {det?.verification?.status ??
                                        comp.verification.status}
                                      {(det?.verification?.reason ??
                                        comp.verification.reason) &&
                                        ` (${pretty(
                                          (det?.verification?.reason ??
                                            comp.verification.reason) ||
                                            "",
                                        )})`}
                                    </dd>
                                  </div>
                                  <div>
                                    <dt>Accounting</dt>
                                    <dd>
                                      {acct?.complete
                                        ? "Complete"
                                        : "Incomplete"}
                                    </dd>
                                  </div>
                                </dl>
                                {det?.attempts && det.attempts.length > 0 && (
                                  <div className="attempts">
                                    {det.attempts.map((a) => (
                                      <div key={a.id}>
                                        <span className="mono">
                                          {a.model}
                                          <small>
                                            {pretty(a.purpose)} · {a.status} ·{" "}
                                            {count(a.input_tokens ?? undefined)}{" "}
                                            in /{" "}
                                            {count(
                                              a.output_tokens ?? undefined,
                                            )}{" "}
                                            out
                                          </small>
                                        </span>
                                        <strong>
                                          {duration(a.inference_ms)}
                                        </strong>
                                      </div>
                                    ))}
                                  </div>
                                )}
                              </div>
                            </div>
                            {det?.correction && (
                              <div className="bts-correction">
                                <h4>Suggested correction</h4>
                                <pre>{det.correction}</pre>
                              </div>
                            )}
                          </div>
                        )}
                      </>
                    ) : null}
                  </div>
                </div>
              );
            })
          )}
        </div>

        <form
          className="chat-composer"
          onSubmit={(e) => {
            e.preventDefault();
            void sendPrompt();
          }}
        >
          <div className="chat-controls">
            <select
              aria-label="Chat task type"
              value={taskType}
              onChange={(e) => setTaskType(e.target.value)}
            >
              {tasks.map((t) => (
                <option key={t} value={t}>
                  {t}
                </option>
              ))}
            </select>
            <select
              aria-label="Chat verification mode"
              value={mode}
              onChange={(e) => setMode(e.target.value)}
            >
              <option value="strict">strict verify</option>
              <option value="background" disabled={!config?.store_content}>
                background verify
                {!config?.store_content ? " (STORE_CONTENT=false)" : ""}
              </option>
              <option value="off">verification off</option>
            </select>
            <select
              aria-label="Max output tokens"
              value={maxTokens}
              onChange={(e) => setMaxTokens(Number(e.target.value))}
            >
              {[256, 512, 1024, 2048, 4096, 8192].map((budget) => (
                <option key={budget} value={budget}>
                  max {budget} tokens
                </option>
              ))}
            </select>
            {taskType === "extraction" && (
              <input
                aria-label="Required fields"
                placeholder="fields: order_id, vendor, total"
                value={options}
                onChange={(e) => setOptions(e.target.value)}
              />
            )}
            {taskType === "classification" && (
              <input
                aria-label="Classification labels"
                placeholder="labels: billing, technical"
                value={labels}
                onChange={(e) => setLabels(e.target.value)}
              />
            )}
            <label
              className="secondary"
              style={{ cursor: "pointer", minHeight: 32, padding: "5px 9px" }}
              title="Attach image (PNG, JPEG, WEBP, GIF)"
            >
              <ImagePlus size={14} /> Attach image
              <input
                type="file"
                accept="image/png,image/jpeg,image/webp,image/gif"
                multiple
                style={{ display: "none" }}
                onChange={(e) => {
                  const files = Array.from(e.target.files ?? []).slice(0, 4);
                  for (const file of files) {
                    const reader = new FileReader();
                    reader.onload = () => {
                      if (typeof reader.result === "string") {
                        setImages((prev) =>
                          prev.length < 4 ? [...prev, reader.result as string] : prev,
                        );
                      }
                    };
                    reader.readAsDataURL(file);
                  }
                  e.target.value = "";
                }}
              />
            </label>
          </div>
          {images.length > 0 && (
            <div className="actions" style={{ gap: 8 }}>
              {images.map((src, idx) => (
                <div
                  key={idx}
                  style={{
                    position: "relative",
                    display: "inline-flex",
                    border: "1px solid var(--line)",
                    borderRadius: 8,
                    overflow: "hidden",
                  }}
                >
                  <img
                    src={src}
                    alt={`Attachment ${idx + 1}`}
                    style={{ width: 52, height: 52, objectFit: "cover" }}
                  />
                  <button
                    type="button"
                    aria-label={`Remove attachment ${idx + 1}`}
                    onClick={() =>
                      setImages((prev) => prev.filter((_, i) => i !== idx))
                    }
                    style={{
                      position: "absolute",
                      top: 2,
                      right: 2,
                      border: 0,
                      borderRadius: "50%",
                      width: 18,
                      height: 18,
                      display: "grid",
                      placeItems: "center",
                      background: "rgba(0,0,0,0.7)",
                      color: "#fff",
                      padding: 0,
                    }}
                  >
                    <X size={11} />
                  </button>
                </div>
              ))}
            </div>
          )}
          <div className="chat-input-row">
            <textarea
              aria-label="Test prompt"
              rows={2}
              placeholder="Ask anything to test routing… (Enter to send, Shift+Enter for new line)"
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey) {
                  e.preventDefault();
                  void sendPrompt();
                }
              }}
            />
            <button
              type="submit"
              className="primary chat-send"
              disabled={busy || !prompt.trim()}
            >
              <Send size={15} /> {busy ? "Running…" : "Send"}
            </button>
          </div>
        </form>
      </div>
    </>
  );
}
