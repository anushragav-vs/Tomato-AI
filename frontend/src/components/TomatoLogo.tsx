export function TomatoLogo({ className = "w-8 h-8" }: { className?: string }) {
  return (
    <svg
      xmlns="http://www.w3.org/2000/svg"
      viewBox="0 0 64 64"
      fill="none"
      className={className}
      aria-hidden="true"
    >
      <defs>
        <linearGradient id="tlBody" x1="12" y1="18" x2="52" y2="54" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#22d3ee" />
          <stop offset="55%" stopColor="#38bdf8" />
          <stop offset="100%" stopColor="#0284c7" />
        </linearGradient>
        <linearGradient id="tlStem" x1="24" y1="8" x2="40" y2="22" gradientUnits="userSpaceOnUse">
          <stop offset="0%" stopColor="#67e8f9" />
          <stop offset="100%" stopColor="#06b6d4" />
        </linearGradient>
      </defs>
      <rect width="64" height="64" rx="15" fill="#081226" />
      <rect
        x="1.5"
        y="1.5"
        width="61"
        height="61"
        rx="13.5"
        stroke="#22d3ee"
        strokeOpacity="0.28"
        strokeWidth="1.5"
      />
      <path
        d="M32 20C19.5 20 12 27.2 12 37.2C12 46.8 19.6 54 32 54C44.4 54 52 46.8 52 37.2C52 27.2 44.5 20 32 20Z"
        fill="url(#tlBody)"
      />
      <path
        d="M32 21V12.5M32 19L23.5 14.5M32 19L40.5 14.5"
        stroke="url(#tlStem)"
        strokeWidth="3.2"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <path
        d="M23 37H28.5L32 31L35.5 41L38.5 37H41"
        stroke="#06101f"
        strokeWidth="2.6"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
      <circle cx="22.5" cy="37" r="2.2" fill="#06101f" />
      <circle cx="41.5" cy="37" r="2.2" fill="#06101f" />
    </svg>
  );
}
