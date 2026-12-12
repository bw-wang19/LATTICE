type Role = "planner" | "executor";

export function RoleMark({ role, size = 25 }: { role: Role; size?: number }) {
  return (
    <svg
      viewBox="0 0 28 28"
      width={size}
      height={size}
      fill="none"
      aria-hidden="true"
      stroke="currentColor"
      strokeWidth="1.6"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {role === "planner" ? (
        <>
          <path d="M5 17 11 8m5-1 5 3M8 20l11-6m-5-5 1 11m-8 1 6 1m5-1 4-6" />
          <circle cx="5" cy="20" r="2.8" />
          <circle cx="13" cy="6" r="2.8" fill="currentColor" />
          <circle cx="23" cy="12" r="2.8" />
          <circle cx="16" cy="22" r="2.8" />
        </>
      ) : (
        <>
          <path d="m3 9 11-6 11 6-11 6z" fill="currentColor" fillOpacity=".1" />
          <path d="m3 14 11 6 11-6M3 19l11 6 11-6" />
          <path d="m10 9 4-2 4 2-4 2z" fill="currentColor" strokeWidth=".8" />
        </>
      )}
    </svg>
  );
}
