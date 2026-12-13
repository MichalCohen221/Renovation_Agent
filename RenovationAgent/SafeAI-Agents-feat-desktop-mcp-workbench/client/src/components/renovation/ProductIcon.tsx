/** Line icons for the product list, keyed by the category id in agent.yaml. */
const PATHS: Record<string, string> = {
  bathtub: "M3 12h18v2a5 5 0 0 1-5 5H8a5 5 0 0 1-5-5zM6 12V6a2 2 0 0 1 4 0M7 19l-1 2M17 19l1 2",
  shower_mixer: "M5 21V7a4 4 0 0 1 8 0v1M9 8h8M10 12v1M13 12v3M16 12v1M10 17v2M16 17v2",
  shower_accessories: "M12 3v5M5 12a7 4 0 0 1 14 0zM7 15v2M12 15v4M17 15v2",
  cornice: "M3 4h18M3 4v5h4v4h4v4h4v3M3 20V9",
  drywall: "M4 4h16v16H4zM12 4v16M7 8v.1M7 16v.1M17 8v.1M17 16v.1",
  artificial_grass: "M3 20h18M6 20c0-5-1-8-3-10M8 20c0-7 1-11 3-14M13 20c0-5 1-8 4-11M17 20c0-4 1-6 4-8",
  sink: "M3 12h18l-2 5a3 3 0 0 1-3 2H8a3 3 0 0 1-3-2zM12 12V6a2 2 0 0 1 4 0v1",
  bathroom_cabinet: "M4 4h16v15H4zM12 4v15M9.5 11v2M14.5 11v2M6 19v2M18 19v2",
  air_conditioner: "M3 5h18v7H3zM6 9h8M7 15c0 2-1 2-1 4M12 15c0 2-1 2-1 4M17 15c0 2-1 2-1 4",
};

export function ProductIcon({ id }: { id: string }) {
  return (
    <svg viewBox="0 0 24 24" width="26" height="26" fill="none" stroke="currentColor"
      strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[id] ?? "M4 8l8-4 8 4v8l-8 4-8-4zM4 8l8 4 8-4M12 12v8"} />
    </svg>
  );
}
