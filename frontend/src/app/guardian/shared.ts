import { childProgress, independence, type Child, type ChildProgress, type GuardianHomework, type Independence, type Tonight } from "@/lib/api";

export interface Family {
  loaded: boolean;
  children: Child[];
  homework: GuardianHomework[];
  evening: Tonight[];
  indep: Record<string, Independence>;
}
export type Notify = (message: string, tone?: "good" | "wrong") => void;

export async function loadChild(id: string): Promise<ChildProgress> {
  const [p, i] = await Promise.all([childProgress(id), independence(id)]);
  return { ...p, independence: i };
}

/** What the overview calls the child's day, to go with the greeting: "Good morning, here is Tara's day" and "Good evening, ... evening". */
export const dayPart = () => {
  const h = new Date().getHours();
  return h >= 17 || h < 5 ? "evening" : "day";
};

export const greeting = () => {
  const h = new Date().getHours();
  return h < 5 ? "Good night" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
};
