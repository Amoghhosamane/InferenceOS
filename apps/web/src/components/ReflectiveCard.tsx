"use client";

import React, { useRef } from "react";
import "./ReflectiveCard.css";

export interface ReflectiveCardProps {
  children: React.ReactNode;
  theme?: "dark";
  tint?: string;
  metalness?: number;
  roughness?: number;
  blurStrength?: number;
  shine?: number;
  glare?: number;
  warp?: number;
  bevel?: number;
  tiltStrength?: number;
  radius?: number;
  statusColor?: string;
  webcam?: boolean;
  width?: string | number;
  height?: string | number;
  className?: string;
}

export default function ReflectiveCard({
  children,
  shine = 0.75,
  glare = 0.35,
  tiltStrength = 8,
  radius = 12,
  width = "100%",
  height,
  className = "",
}: ReflectiveCardProps) {
  const ref = useRef<HTMLDivElement>(null);

  const handleMove = (e: React.PointerEvent<HTMLDivElement>) => {
    const el = ref.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    const px = (e.clientX - rect.left) / Math.max(rect.width, 1);
    const py = (e.clientY - rect.top) / Math.max(rect.height, 1);
    const rx = (0.5 - py) * tiltStrength;
    const ry = (px - 0.5) * tiltStrength;
    el.style.setProperty("--rc-mx", `${(px * 100).toFixed(1)}%`);
    el.style.setProperty("--rc-my", `${(py * 100).toFixed(1)}%`);
    el.style.setProperty("--rc-rx", `${rx.toFixed(2)}deg`);
    el.style.setProperty("--rc-ry", `${ry.toFixed(2)}deg`);
  };

  const handleLeave = () => {
    const el = ref.current;
    if (!el) return;
    el.style.setProperty("--rc-mx", "50%");
    el.style.setProperty("--rc-my", "50%");
    el.style.setProperty("--rc-rx", "0deg");
    el.style.setProperty("--rc-ry", "0deg");
  };

  return (
    <div
      ref={ref}
      onPointerMove={handleMove}
      onPointerLeave={handleLeave}
      className={`reflective-card ${className}`.trim()}
      style={
        {
          width,
          minHeight: height,
          borderRadius: `${radius}px`,
          "--rc-glare": glare,
          "--rc-shine": shine,
        } as React.CSSProperties
      }
    >
      <div className="reflective-card-content">{children}</div>
    </div>
  );
}
