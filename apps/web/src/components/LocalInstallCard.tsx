"use client";

import React, { useEffect, useState } from "react";
import { Check, Copy } from "lucide-react";

type InstallOs = "windows" | "macos" | "linux";

const INSTALL_TABS: Record<InstallOs, { label: string; commands: string }> = {
  windows: {
    label: "Windows",
    commands: `git clone https://github.com/Amoghhosamane/InferenceOS.git
cd InferenceOS
py -m venv .venv
.\\.venv\\Scripts\\Activate.ps1
# Use pip install -e . on non-NVIDIA systems
pip install -e ".[gpu]"
inferenceos doctor
inferenceos up`,
  },
  macos: {
    label: "macOS",
    commands: `git clone https://github.com/Amoghhosamane/InferenceOS.git
cd InferenceOS
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
inferenceos doctor
inferenceos up`,
  },
  linux: {
    label: "Linux",
    commands: `git clone https://github.com/Amoghhosamane/InferenceOS.git
cd InferenceOS
python3 -m venv .venv
source .venv/bin/activate
# Use pip install -e . on non-NVIDIA systems
pip install -e ".[gpu]"
inferenceos doctor
inferenceos up`,
  },
};

export default function LocalInstallCard() {
  // Default to "linux" during SSR to avoid hydration mismatches.
  const [osTab, setOsTab] = useState<InstallOs>("linux");
  const [copied, setCopied] = useState(false);

  useEffect(() => {
    const ua = navigator.userAgent.toLowerCase();
    if (ua.includes("win")) {
      setOsTab("windows");
    } else if (ua.includes("mac")) {
      setOsTab("macos");
    } else {
      setOsTab("linux");
    }
  }, []);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(INSTALL_TABS[osTab].commands);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="border border-[#1E2A21] bg-[#0B0F0C]">
      <div className="flex items-center justify-between border-b border-[#1E2A21] bg-[#101611] px-2">
        <div className="flex" role="tablist" aria-label="Local install operating system">
          {(["windows", "macos", "linux"] as InstallOs[]).map((tab) => (
            <button
              key={tab}
              type="button"
              role="tab"
              aria-selected={osTab === tab}
              onClick={() => setOsTab(tab)}
              className={`px-3 py-2 font-mono text-xs transition ${
                osTab === tab
                  ? "border-b-2 border-[#849456] text-[#A3B372]"
                  : "text-[#9CA89E] hover:text-[#EDF1ED]"
              }`}
            >
              {INSTALL_TABS[tab].label}
            </button>
          ))}
        </div>
        <button
          type="button"
          onClick={handleCopy}
          className="inline-flex items-center gap-1.5 px-2 font-mono text-xs text-[#A3B372] transition hover:text-[#EDF1ED]"
          aria-label="Copy local install commands"
        >
          {copied ? <Check size={13} /> : <Copy size={13} />}
          {copied ? "Copied" : "Copy"}
        </button>
      </div>
      <pre className="overflow-x-auto p-4 font-mono text-xs leading-relaxed text-[#EDF1ED]">
        <code>{INSTALL_TABS[osTab].commands}</code>
      </pre>
    </div>
  );
}
