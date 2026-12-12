import { memo, useId } from "react";

// A projected lattice. Both families of curves and the highlighted intersections
// use the same coordinates. There is no graph data or layout engine behind it.
function point(u: number, v: number) {
  const hill = (x: number, y: number, w: number, d: number) =>
    Math.exp(-(((u - x) / w) ** 2 + ((v - y) / d) ** 2));
  const z =
    67 * hill(0.335, 0.59, 0.132, 0.39) +
    112 * hill(0.685, 0.38, 0.159, 0.41) +
    24 * hill(0.93, 0.86, 0.09, 0.33) -
    13 * hill(0.49, 0.74, 0.12, 0.44);
  return [
    +(-10 + u * 448 + v * 88).toFixed(1),
    +(102 + v * 67 - z - 17 * u).toFixed(1),
  ];
}

function curve(n: number, sample: (t: number) => number[]) {
  return (
    "M" +
    Array.from({ length: n + 1 }, (_, i) => sample(i / n).join(",")).join(" ")
  );
}

// Reuse the finished drawing on every keypress and during progress updates.
export const Surface = memo(function Surface() {
  const spectrum = useId();
  return (
    <svg
      viewBox="0 -14 504 198"
      className="lf-surface"
      aria-hidden="true"
      fill="none"
    >
      <defs>
        <linearGradient
          id={spectrum}
          gradientUnits="userSpaceOnUse"
          x1="0"
          x2="504"
        >
          <stop stopColor="#8ce8c1" stopOpacity="0" />
          <stop offset=".32" stopColor="#8ce8c1" />
          <stop offset=".55" stopColor="#8bc8d1" />
          <stop offset=".76" stopColor="#b79ae9" />
          <stop offset="1" stopColor="#b79ae9" stopOpacity="0" />
        </linearGradient>
      </defs>
      <g stroke={`url(#${spectrum})`} strokeWidth=".8">
        {Array.from({ length: 25 }, (_, i) => (
          <path
            key={i}
            d={curve(96, (u) => point(u, i / 24))}
            opacity={
              i === 9 || i === 14
                ? 0.92
                : 0.15 + 0.26 * Math.sin((Math.PI * i) / 24)
            }
          />
        ))}
        {Array.from({ length: 49 }, (_, i) => (
          <path
            key={i}
            d={curve(24, (v) => point(i / 48, v))}
            opacity={i % 8 === 0 ? 0.56 : 0.24}
          />
        ))}
      </g>
      {[
        [8, 9],
        [16, 14],
        [23, 9],
        [28, 14],
        [33, 9],
        [37, 17],
        [41, 9],
      ].map(([u, v]) => {
        const [x, y] = point(u / 48, v / 24);
        const peak = u === 16 || u === 33;
        const color = u < 23 ? "#8ce8c1" : u < 30 ? "#9ed5e0" : "#c3a2ff";
        return (
          <g key={u} transform={`translate(${x},${y})`} stroke={color}>
            {peak && (
              <>
                <path
                  strokeDasharray="2 4"
                  d={`M0 10V${171 - y}`}
                  opacity=".55"
                />
                <circle
                  className={u === 16 ? "lf-plan-peak" : "lf-exec-peak"}
                  r="9"
                  strokeOpacity=".45"
                  fill={color}
                  fillOpacity=".08"
                />
                <path d={`M-3 ${172 - y}h6m-3 -3v6`} opacity=".75" />
              </>
            )}
            <circle
              r={peak ? 3.7 : 2.2}
              fill={peak ? color : "#11171d"}
              strokeWidth="1.2"
            />
          </g>
        );
      })}
    </svg>
  );
});
