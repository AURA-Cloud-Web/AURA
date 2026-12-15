"use client"

import { useId } from "react"
import { cn } from "@/lib/utils"

export interface BrandMarkProps {
  size?: number
  className?: string
  showCharm?: boolean
  /** When true, highlights and animates the brand mark during AI streaming / thinking. */
  isActive?: boolean
  /** Alias for `isActive` when indicating active AI thinking state. */
  isThinking?: boolean
  /** Enables continuous subtle idle motion (charm sway, spark float, orbital shimmer). */
  animated?: boolean
}

const HAS_EXPLICIT_SIZE_CLASS = /\b(?:size|w|h)-/
const IS_TINY_SIZE_CLASS = /\b(?:size|w|h)-[1-5](?:\b|\.)/

export function BrandMark({
  size,
  className,
  showCharm = true,
  isActive = false,
  isThinking = false,
  animated = false,
}: BrandMarkProps) {
  const uid = useId().replace(/:/g, "")
  const id = (name: string) => `${uid}-${name}`

  const active = Boolean(isActive || isThinking)
  const renderCharm =
    showCharm &&
    (size !== undefined ? size >= 24 : !IS_TINY_SIZE_CLASS.test(className ?? ""))
  const useDefaultBox = size === undefined && !HAS_EXPLICIT_SIZE_CLASS.test(className ?? "")

  return (
    <span
      className={cn(
        "aura-logo-root relative inline-flex shrink-0 aspect-square items-center justify-center select-none transition-transform duration-300",
        animated && "aura-logo-animated",
        active && "brand-mark-active aura-logo-is-active",
        useDefaultBox && "size-9",
        className,
      )}
      style={size !== undefined ? { width: size, height: size } : undefined}
    >
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 512 512"
        width={size}
        height={size}
        fill="none"
        className={cn(
          "size-full transition-transform duration-300",
          active && "scale-[1.03]",
        )}
        aria-label="AURA 2.0 Logo"
        role="img"
      >
        <defs>
          {/* Squircle background & rim gradients */}
          <radialGradient id={id("bgGlow")} cx="46%" cy="42%" r="62%">
            <stop offset="0%" stopColor="#072268" />
            <stop offset="55%" stopColor="#041447" />
            <stop offset="100%" stopColor="#020B2B" />
          </radialGradient>

          <radialGradient id={id("centerHalo")} cx="44%" cy="46%" r="42%">
            <stop offset="0%" stopColor="#2563EB" stopOpacity="0.34" />
            <stop offset="55%" stopColor="#1D4ED8" stopOpacity="0.12" />
            <stop offset="100%" stopColor="#041447" stopOpacity="0" />
          </radialGradient>

          <linearGradient id={id("bgTopSheen")} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#1D4ED8" stopOpacity="0.30" />
            <stop offset="45%" stopColor="#0B2A7A" stopOpacity="0.05" />
            <stop offset="100%" stopColor="#1E40AF" stopOpacity="0.22" />
          </linearGradient>

          <linearGradient id={id("rimStroke")} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#38BDF8" />
            <stop offset="28%" stopColor="#2563EB" />
            <stop offset="55%" stopColor="#60A5FA" />
            <stop offset="82%" stopColor="#1D4ED8" />
            <stop offset="100%" stopColor="#38BDF8" />
          </linearGradient>

          {/* Orbital ring strokes */}
          <linearGradient id={id("orbitLeft")} x1="0%" y1="100%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="#38BDF8" stopOpacity="0" />
            <stop offset="35%" stopColor="#38BDF8" stopOpacity="0.88" />
            <stop offset="70%" stopColor="#60A5FA" stopOpacity="0.4" />
            <stop offset="100%" stopColor="#38BDF8" stopOpacity="0" />
          </linearGradient>

          <linearGradient id={id("orbitRight")} x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="#38BDF8" stopOpacity="0" />
            <stop offset="55%" stopColor="#38BDF8" stopOpacity="0.88" />
            <stop offset="100%" stopColor="#60A5FA" stopOpacity="0" />
          </linearGradient>

          {/* White ribbon surfaces */}
          <linearGradient id={id("whiteLeftLeg")} x1="15%" y1="10%" x2="85%" y2="90%">
            <stop offset="0%" stopColor="#FFFFFF" />
            <stop offset="68%" stopColor="#F1F6FF" />
            <stop offset="100%" stopColor="#CBDDFB" />
          </linearGradient>

          <linearGradient id={id("whiteRightLeg")} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#FFFFFF" />
            <stop offset="55%" stopColor="#EFF5FF" />
            <stop offset="100%" stopColor="#D5E4FC" />
          </linearGradient>

          <linearGradient id={id("whiteSweep")} x1="10%" y1="20%" x2="90%" y2="90%">
            <stop offset="0%" stopColor="#FFFFFF" />
            <stop offset="60%" stopColor="#EEF4FF" />
            <stop offset="100%" stopColor="#C8DCFA" />
          </linearGradient>

          <linearGradient id={id("backShelf")} x1="0%" y1="0%" x2="0%" y2="100%">
            <stop offset="0%" stopColor="#9EB9E6" />
            <stop offset="45%" stopColor="#E2ECFC" />
            <stop offset="100%" stopColor="#C4D7F5" />
          </linearGradient>

          {/* Cobalt / Electric Blue ribbon surfaces */}
          <linearGradient id={id("blueInnerLeft")} x1="25%" y1="0%" x2="75%" y2="100%">
            <stop offset="0%" stopColor="#0B3BB8" />
            <stop offset="50%" stopColor="#1D5FF0" />
            <stop offset="100%" stopColor="#0E44CC" />
          </linearGradient>

          <linearGradient id={id("blueFrontDiag")} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#1E66FF" />
            <stop offset="32%" stopColor="#38BDF8" />
            <stop offset="68%" stopColor="#1A56EE" />
            <stop offset="100%" stopColor="#0A34A8" />
          </linearGradient>

          <linearGradient id={id("blueLowerRight")} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#092E96" />
            <stop offset="45%" stopColor="#1456E8" />
            <stop offset="100%" stopColor="#1D6BFF" />
          </linearGradient>

          <linearGradient id={id("blueCrossbarMain")} x1="0%" y1="85%" x2="100%" y2="15%">
            <stop offset="0%" stopColor="#0A2E9C" />
            <stop offset="28%" stopColor="#1657EC" />
            <stop offset="66%" stopColor="#2684FF" />
            <stop offset="92%" stopColor="#38BDF8" />
            <stop offset="100%" stopColor="#1D63F2" />
          </linearGradient>

          <linearGradient id={id("blueCrossbarBand")} x1="0%" y1="75%" x2="100%" y2="25%">
            <stop offset="0%" stopColor="#1E68FF" stopOpacity="0.15" />
            <stop offset="45%" stopColor="#38BDF8" stopOpacity="0.55" />
            <stop offset="85%" stopColor="#7DD3FC" stopOpacity="0.72" />
            <stop offset="100%" stopColor="#38BDF8" stopOpacity="0.2" />
          </linearGradient>

          <linearGradient id={id("blueCrossbarShadow")} x1="0%" y1="0%" x2="100%" y2="0%">
            <stop offset="0%" stopColor="#071E6B" stopOpacity="0.88" />
            <stop offset="55%" stopColor="#1247C8" stopOpacity="0.45" />
            <stop offset="100%" stopColor="#1E66FF" stopOpacity="0" />
          </linearGradient>

          {/* Sparks & Nimbu-Mirchi Charm gradients */}
          <linearGradient id={id("sparkTri1")} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#60C5FF" />
            <stop offset="55%" stopColor="#2580FF" />
            <stop offset="100%" stopColor="#185AE0" />
          </linearGradient>

          <linearGradient id={id("sparkTri2")} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#9BE7FF" />
            <stop offset="60%" stopColor="#38BDF8" />
            <stop offset="100%" stopColor="#2286F5" />
          </linearGradient>

          <radialGradient id={id("sparkDot1")} cx="35%" cy="35%" r="65%">
            <stop offset="0%" stopColor="#9BE7FF" />
            <stop offset="60%" stopColor="#38BDF8" />
            <stop offset="100%" stopColor="#1D6FE8" />
          </radialGradient>

          <radialGradient id={id("sparkDot2")} cx="35%" cy="35%" r="65%">
            <stop offset="0%" stopColor="#C4F4FF" />
            <stop offset="60%" stopColor="#5CE1FF" />
            <stop offset="100%" stopColor="#26A6F5" />
          </radialGradient>

          <linearGradient id={id("charmLeaf")} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#E0F7FF" />
            <stop offset="48%" stopColor="#38BDF8" />
            <stop offset="100%" stopColor="#0284C7" />
          </linearGradient>

          <radialGradient id={id("nimbuGrad")} cx="35%" cy="32%" r="68%">
            <stop offset="0%" stopColor="#F0F9FF" />
            <stop offset="30%" stopColor="#7DD3FC" />
            <stop offset="70%" stopColor="#2563EB" />
            <stop offset="100%" stopColor="#0C2D84" />
          </radialGradient>

          <linearGradient id={id("mirchiGrad")} x1="15%" y1="8%" x2="88%" y2="92%">
            <stop offset="0%" stopColor="#BAE6FD" />
            <stop offset="36%" stopColor="#38BDF8" />
            <stop offset="74%" stopColor="#1D4ED8" />
            <stop offset="100%" stopColor="#0B1F5E" />
          </linearGradient>

          <linearGradient id={id("floorGlow")} x1="0%" y1="50%" x2="100%" y2="50%">
            <stop offset="0%" stopColor="#38BDF8" stopOpacity="0" />
            <stop offset="35%" stopColor="#38BDF8" stopOpacity="0.55" />
            <stop offset="50%" stopColor="#BAE6FD" stopOpacity="0.95" />
            <stop offset="65%" stopColor="#38BDF8" stopOpacity="0.55" />
            <stop offset="100%" stopColor="#38BDF8" stopOpacity="0" />
          </linearGradient>

          <filter id={id("softGlow")} x="-40%" y="-40%" width="180%" height="180%">
            <feGaussianBlur stdDeviation="5" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>

          <filter id={id("charmDrop")} x="-40%" y="-20%" width="180%" height="150%">
            <feDropShadow dx="0" dy="4" stdDeviation="4.5" floodColor="#020B2B" floodOpacity="0.72" />
          </filter>

          <filter id={id("floorBlur")} x="-20%" y="-200%" width="140%" height="500%">
            <feGaussianBlur stdDeviation="5" />
          </filter>

          <filter id={id("badgeShadow")} x="-12%" y="-12%" width="124%" height="124%">
            <feDropShadow dx="0" dy="6" stdDeviation="10" floodColor="#1D4ED8" floodOpacity="0.32" />
          </filter>

          <clipPath id={id("squircleClip")}>
            <rect x="26" y="22" width="460" height="460" rx="104" />
          </clipPath>
        </defs>

        {/* Main Rounded-Square App Badge */}
        <g filter={`url(#${id("badgeShadow")})`}>
          <rect x="26" y="22" width="460" height="460" rx="104" fill={`url(#${id("bgGlow")})`} />
          <rect x="26" y="22" width="460" height="460" rx="104" fill={`url(#${id("bgTopSheen")})`} />
        </g>

        {/* Interior ambient effects clipped to badge */}
        <g clipPath={`url(#${id("squircleClip")})`}>
          <rect x="26" y="22" width="460" height="460" fill={`url(#${id("centerHalo")})`} />

          {/* Orbital Cyan Arcs */}
          <path
            className="aura-logo-orbit-left"
            d="M 62 288 C 56 176 126 76 264 52"
            stroke={`url(#${id("orbitLeft")})`}
            strokeWidth="2.4"
            strokeLinecap="round"
          />
          <path
            className="aura-logo-orbit-right"
            d="M 432 178 C 460 236 456 300 422 346"
            stroke={`url(#${id("orbitRight")})`}
            strokeWidth="2.4"
            strokeLinecap="round"
          />

          {/* Bottom Floor Reflection */}
          <g className="aura-logo-floor">
            <ellipse
              cx="250"
              cy="424"
              rx="110"
              ry="3.2"
              fill={`url(#${id("floorGlow")})`}
              filter={`url(#${id("floorBlur")})`}
            />
            <rect
              x="148"
              y="422.5"
              width="204"
              height="2"
              rx="1"
              fill={`url(#${id("floorGlow")})`}
              opacity="0.85"
            />
          </g>

          {/* Folded Architectural Ribbon 'A' */}
          <g>
            <path d="M 192 365 L 348 365 L 328 315 L 222 338 Z" fill={`url(#${id("backShelf")})`} />
            <path
              d="M 239 138 L 160 289 C 176 284 192 279 208 274 L 258 173 Z"
              fill={`url(#${id("blueInnerLeft")})`}
            />
            <path
              d="M 86 344 L 202 108 C 206 101 212 99 218 103 L 239 138 L 160 289 C 129 302 104 320 86 344 Z"
              fill={`url(#${id("whiteLeftLeg")})`}
            />
            <path
              d="M 206 103 C 211 100 216 102 221 109 L 239 138 L 228 158 L 204 114 Z"
              fill="#94B5EC"
              opacity="0.32"
            />
            <path
              d="M 244 100 L 272 100 C 288 100 299 109 307 123 L 317 141 C 319 144 316 147 313 149 C 308 153 309 161 314 167 L 356 213 C 365 223 372 237 379 252 L 455 411 L 414 411 L 354 294 L 255 110 C 251 103 248 100 244 100 Z"
              fill={`url(#${id("whiteRightLeg")})`}
            />
            <path
              d="M 210 100 L 246 100 C 256 100 264 108 272 122 L 340 250 L 297 264 L 232 136 C 223 118 216 105 210 100 Z"
              fill={`url(#${id("blueFrontDiag")})`}
            />
            <path
              d="M 322 318 L 366 306 L 416 411 L 382 411 C 372 411 365 404 358 390 Z"
              fill={`url(#${id("blueLowerRight")})`}
            />
            <path d="M 322 318 L 366 306 L 375 324 L 331 336 Z" fill="#05174D" opacity="0.55" />
            <path
              d="M 60 411 C 84 360 120 322 174 298 C 198 287 224 279 252 271 C 220 288 192 312 174 348 L 150 394 C 143 406 136 411 124 411 Z"
              fill={`url(#${id("whiteSweep")})`}
            />
            <path
              d="M 148 397 C 168 352 192 310 236 286 C 278 263 324 252 350 236 C 360 230 365 224 367 218 C 375 232 384 250 394 272 L 415 321 C 402 308 386 304 366 308 C 316 320 250 344 198 368 C 176 378 160 388 148 397 Z"
              fill={`url(#${id("blueCrossbarMain")})`}
            />
            <path
              d="M 192 332 C 226 304 282 282 344 260 C 363 253 375 244 381 236 L 393 264 C 380 274 360 282 334 290 C 276 309 220 326 178 352 Z"
              fill={`url(#${id("blueCrossbarBand")})`}
            />
            <path
              d="M 220 295 C 266 270 318 256 350 237 C 360 231 365 225 367 219"
              stroke="#93E5FF"
              strokeWidth="2"
              strokeLinecap="round"
              opacity="0.75"
            />
            <path
              d="M 148 397 C 168 352 192 310 236 286 C 216 308 198 338 184 373 C 170 381 158 389 148 397 Z"
              fill={`url(#${id("blueCrossbarShadow")})`}
            />
          </g>

          {/* Hanging Nimbu & Mirchi Charm (pivots cleanly at inner apex fold seam 256, 181) */}
          {renderCharm && (
            <g className="aura-logo-charm" filter={`url(#${id("charmDrop")})`}>
              <g transform="translate(256 181) scale(0.81) translate(-249 -181)">
                <line
                  x1="249"
                  y1="181"
                  x2="249"
                  y2="230"
                  stroke="#E0F7FF"
                  strokeWidth="2.4"
                  strokeLinecap="round"
                />
                <ellipse
                  cx="249"
                  cy="226"
                  rx="4.4"
                  ry="2.7"
                  fill="#EFF6FF"
                  stroke="#041447"
                  strokeWidth="1.2"
                />
                <path
                  d="M 247 231 C 235 229 225 236 218 247 C 231 246 241 241 247 233 Z"
                  fill={`url(#${id("charmLeaf")})`}
                  stroke="#BAE6FD"
                  strokeWidth="1"
                />
                <path
                  d="M 251 231 C 261 229 270 235 276 245 C 265 245 257 241 251 233 Z"
                  fill={`url(#${id("charmLeaf")})`}
                  stroke="#BAE6FD"
                  strokeWidth="1"
                />
                <path
                  d="M 249 235 C 252.5 235 254.5 238 258 240 C 266 244.5 270 253 270 262 C 270 273 263 282 254.5 285.5 C 252 286.5 251 289.5 249 289.5 C 247 289.5 246 286.5 243.5 285.5 C 235 282 228 273 228 262 C 228 253 232 244.5 240 240 C 243.5 238 245.5 235 249 235 Z"
                  fill={`url(#${id("nimbuGrad")})`}
                  stroke="#BAE6FD"
                  strokeWidth="1.4"
                />
                <ellipse
                  cx="241"
                  cy="254"
                  rx="5.2"
                  ry="9"
                  transform="rotate(-16 241 254)"
                  fill="#F0F9FF"
                  opacity="0.56"
                />
                <line
                  x1="249"
                  y1="289.5"
                  x2="249"
                  y2="311"
                  stroke="#E0F7FF"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                />
                <path
                  d="M 249 303 C 243.5 300.5 238 302 235.5 306.5"
                  stroke="#BAE6FD"
                  strokeWidth="1.9"
                  strokeLinecap="round"
                />
                <ellipse
                  cx="249"
                  cy="310"
                  rx="3.8"
                  ry="2.3"
                  fill="#EFF6FF"
                  stroke="#041447"
                  strokeWidth="1.1"
                />
                <path
                  d="M 240 323 C 242.5 315 245.5 312 249 312 C 252.5 312 255.5 315 258 323 C 254.5 321 252 324 249 321 C 246 324 243.5 321 240 323 Z"
                  fill="#93E5FF"
                  stroke="#0C2D84"
                  strokeWidth="1.1"
                />
                <path
                  d="M 240 323 C 238 339 239 358 235.5 373 C 233 385 229 394 226.5 402 C 226 404.5 228.5 405.5 230.5 403.5 C 239.5 396 248.5 383.5 254 369.5 C 259.5 354 261.5 338 258 323 C 253.5 320.5 244.5 320.5 240 323 Z"
                  fill={`url(#${id("mirchiGrad")})`}
                  stroke="#BAE6FD"
                  strokeWidth="1.4"
                />
                <path
                  d="M 244.5 328 C 243.5 343 242 358 238 373.5 C 236 381 233.5 388 230.5 394"
                  stroke="#E0F7FF"
                  strokeOpacity="0.82"
                  strokeWidth="2.2"
                  strokeLinecap="round"
                />
              </g>
            </g>
          )}

          {/* Four Ascending Geometric Particles */}
          <g filter={`url(#${id("softGlow")})`}>
            <g className="aura-logo-spark aura-logo-spark-1">
              <path
                d="M 327 155 L 354 148 C 358 147 360 150 359 154 L 351 178 C 350 182 346 183 343 180 L 325 162 C 322 159 323 156 327 155 Z"
                fill={`url(#${id("sparkTri1")})`}
                stroke="#7DD3FC"
                strokeWidth="1.4"
              />
            </g>
            <g className="aura-logo-spark aura-logo-spark-2">
              <path
                d="M 355 125 L 382 119 C 386 118 388 121 387 125 L 379 149 C 378 153 374 154 371 151 L 353 132 C 350 129 351 126 355 125 Z"
                fill={`url(#${id("sparkTri2")})`}
                stroke="#BAE6FD"
                strokeWidth="1.4"
              />
            </g>
            <circle
              className="aura-logo-spark aura-logo-spark-3"
              cx="401"
              cy="105"
              r="11.5"
              fill={`url(#${id("sparkDot1")})`}
              stroke="#93E5FF"
              strokeWidth="1.2"
            />
            <circle
              className="aura-logo-spark aura-logo-spark-4"
              cx="429"
              cy="82"
              r="10.8"
              fill={`url(#${id("sparkDot2")})`}
              stroke="#CFFAFE"
              strokeWidth="1.2"
            />
          </g>
        </g>

        {/* Crisp Glowing Outer Squircle Rim */}
        <rect
          x="26"
          y="22"
          width="460"
          height="460"
          rx="104"
          stroke={`url(#${id("rimStroke")})`}
          strokeWidth="3.6"
        />
        <rect
          x="29.5"
          y="25.5"
          width="453"
          height="453"
          rx="101"
          stroke="#93C5FD"
          strokeOpacity="0.28"
          strokeWidth="1.2"
        />
      </svg>
    </span>
  )
}
