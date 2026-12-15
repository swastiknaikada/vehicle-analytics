const paths = {
  car: (
    <>
      <path d="M4 14l1.8-5.2A2 2 0 0 1 7.7 7.4h8.6a2 2 0 0 1 1.9 1.4L20 14" />
      <path d="M3 14h18v4h-2.2M3 18h2.2" />
      <circle cx="7.2" cy="18" r="1.8" />
      <circle cx="16.8" cy="18" r="1.8" />
    </>
  ),
  inbound: (
    <>
      <path d="M12 4v15" />
      <path d="M6 13l6 6 6-6" />
    </>
  ),
  outbound: (
    <>
      <path d="M12 20V5" />
      <path d="M6 11l6-6 6 6" />
    </>
  ),
  rate: (
    <>
      <path d="M3 12h4l2.2-6 3.4 12L15 12h6" />
    </>
  ),
  camera: (
    <>
      <rect x="3" y="6" width="13" height="11" rx="2" />
      <path d="M16 10l5-3v9l-5-3" />
    </>
  ),
  database: (
    <>
      <ellipse cx="12" cy="5.5" rx="8" ry="3" />
      <path d="M4 5.5v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" />
      <path d="M4 11.5v6c0 1.7 3.6 3 8 3s8-1.3 8-3v-6" />
    </>
  ),
  line: (
    <>
      <path d="M4 12h16" strokeDasharray="2 3" />
      <circle cx="12" cy="12" r="2" fill="currentColor" stroke="none" />
    </>
  ),
};

export default function Icon({ name, size = 20, className = "" }) {
  return (
    <svg
      className={className}
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.7"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name] || paths.car}
    </svg>
  );
}
