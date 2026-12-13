/** Eligibility requirements inputs, shared by "New job" and "Edit requirements" on the board. */

export const EMPTY_REQUIREMENTS = { min_cgpa: "", min_years: "", graduation_years: "", must_have: "" };

const list = (s) =>
  s
    .split(",")
    .map((x) => x.trim())
    .filter(Boolean);

/** Form strings -> API body. Empty fields mean "no requirement". */
export function toRequirements(form) {
  return {
    min_cgpa: form.min_cgpa === "" ? null : Number(form.min_cgpa),
    min_years: form.min_years === "" ? null : Number(form.min_years),
    graduation_years: list(form.graduation_years).map(Number),
    must_have: list(form.must_have),
  };
}

/** API requirements (or null) -> form strings. */
export function fromRequirements(req) {
  if (!req) return { ...EMPTY_REQUIREMENTS };
  return {
    min_cgpa: req.min_cgpa ?? "",
    min_years: req.min_years ?? "",
    graduation_years: (req.graduation_years || []).join(", "),
    must_have: (req.must_have || []).join(", "),
  };
}

/** Short human summary, e.g. ["CGPA ≥ 7", "2027 batch", "internship"]. */
export function summarize(req) {
  if (!req) return [];
  const out = [];
  if (req.min_cgpa != null) out.push(`CGPA ≥ ${req.min_cgpa}`);
  if (req.min_years != null) out.push(`≥ ${req.min_years} yr exp.`);
  if (req.graduation_years?.length) out.push(`${req.graduation_years.join("/")} batch`);
  (req.must_have || []).forEach((m) => out.push(m));
  return out;
}

export default function RequirementsFields({ value, onChange }) {
  const set = (key) => (e) => onChange({ ...value, [key]: e.target.value });
  return (
    <>
      <label>
        Minimum CGPA <small>(10-point scale)</small>
        <input type="number" min="0" max="10" step="0.01" value={value.min_cgpa} onChange={set("min_cgpa")} />
      </label>
      <label>
        Minimum experience <small>(years)</small>
        <input type="number" min="0" step="0.5" value={value.min_years} onChange={set("min_years")} />
      </label>
      <label>
        Graduation years <small>(comma separated)</small>
        <input placeholder="2027, 2028" value={value.graduation_years} onChange={set("graduation_years")} />
      </label>
      <label>
        Must have <small>(comma separated)</small>
        <input placeholder="internship, hackathon" value={value.must_have} onChange={set("must_have")} />
      </label>
    </>
  );
}
