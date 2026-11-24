export const SEASONS = [
  { id: "spring", name: "春生", tint: "春色", title: "春山新绿", color: "#91a56b" },
  { id: "summer", name: "夏荫", tint: "夏色", title: "绿荫深处", color: "#426858" },
  { id: "autumn", name: "秋染", tint: "秋色", title: "一溪秋色", color: "#b36540" },
  { id: "winter", name: "冬雪", tint: "冬色", title: "小亭听雪", color: "#7893a3" },
];

export function artUrl(scene, season) {
  return new URL(`./art/${scene}/${season}.webp`, import.meta.url).href;
}
