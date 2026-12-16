/**
 * Veylora's mark — a clean geometric recreation of the owner-supplied
 * shield artwork: a navy shield outline forming a "V", with an arrowhead
 * rising to the top-right. Inline SVG (transparent background) so it stays
 * crisp at every size; stroked in the logo's deep navy (#16242E) so it
 * stays visible on the light Stillwater surfaces. The
 * `size` prop keeps every existing call site working. The export name is
 * kept unchanged — internal identifiers are out of scope for the rename.
 */
export function AlanMark({ size = 32 }: { size?: number }) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 64 64"
      role="img"
      aria-label="Veylora"
      style={{ display: "block", flex: "0 0 auto" }}
    >
      <g
        fill="none"
        stroke="#16242E"
        strokeLinecap="round"
        strokeLinejoin="round"
      >
        {/* Shield outline */}
        <path
          d="M32 3 L55 9.5 V29 C55 45 45.5 55.5 32 61 C18.5 55.5 9 45 9 29 V9.5 Z"
          strokeWidth="3"
        />
        {/* The V — its right arm rises into the arrow shaft */}
        <path d="M18 16 L32 47 L46 14" strokeWidth="4.5" />
        {/* Arrowhead at the top-right */}
        <path d="M36.5 13.5 H46.5 V23.5" strokeWidth="4.5" />
      </g>
    </svg>
  );
}
