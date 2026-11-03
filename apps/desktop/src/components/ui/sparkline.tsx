export function Sparkline({
  values,
  color,
  max,
  width = 56,
  height = 18,
}: {
  values: number[];
  color: string;
  /** Fixed ceiling (e.g. 100 for percentages). Defaults to the largest value seen. */
  max?: number | undefined;
  width?: number;
  height?: number;
}) {
  if (values.length < 2) return <svg width={width} height={height} aria-hidden />;
  const top = max ?? Math.max(1, ...values);
  const step = width / (values.length - 1);
  const points = values
    .map((v, i) => `${(i * step).toFixed(1)},${(height - (Math.min(v, top) / top) * (height - 2) - 1).toFixed(1)}`)
    .join(" ");
  return (
    <svg width={width} height={height} aria-hidden>
      <polyline points={points} fill="none" stroke={color} strokeWidth={1.5} strokeLinejoin="round" />
    </svg>
  );
}
