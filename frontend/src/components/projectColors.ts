export interface NodeColor {
  name: string;
  fill: string;
  hover: string;
}

export const NODE_COLORS: NodeColor[] = [
  { name: "Indigo", fill: "#6366f1", hover: "#4f46e5" },
  { name: "Teal", fill: "#14b8a6", hover: "#0d9488" },
  { name: "Rose", fill: "#f43f5e", hover: "#e11d48" },
  { name: "Amber", fill: "#f59e0b", hover: "#d97706" },
  { name: "Sky", fill: "#0ea5e9", hover: "#0284c7" },
  { name: "Violet", fill: "#8b5cf6", hover: "#7c3aed" },
];

export const DEFAULT_NODE_COLOR = NODE_COLORS[0];
