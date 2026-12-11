const FACES: Record<string, { emoji: string; bg: string }> = {
  star: { emoji: "⭐", bg: "bg-check-bg" },
  rocket: { emoji: "🚀", bg: "bg-[#e6ecf8]" },
  fox: { emoji: "🦊", bg: "bg-[#fbe8dc]" },
  owl: { emoji: "🦉", bg: "bg-[#efe9dc]" },
  turtle: { emoji: "🐢", bg: "bg-good-bg" },
  robot: { emoji: "🤖", bg: "bg-[#e8e8f0]" },
  cat: { emoji: "🐱", bg: "bg-[#f6e6ef]" },
  dino: { emoji: "🦖", bg: "bg-[#e1f1e4]" },
};

export const avatarEmoji = (name: string) => (FACES[name] ?? FACES.star).emoji;
export const AVATARS = Object.keys(FACES);

export function Avatar({ name, size = "lg" }: { name: string; size?: "sm" | "md" | "lg" }) {
  const f = FACES[name] ?? FACES.star;
  const dim = size === "lg" ? "h-28 w-28 text-6xl" : size === "md" ? "h-14 w-14 text-3xl" : "h-10 w-10 text-2xl";
  return <span className={`grid shrink-0 place-items-center rounded-full ${f.bg} ${dim}`} aria-hidden>{f.emoji}</span>;
}
