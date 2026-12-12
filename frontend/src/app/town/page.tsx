"use client";
import { Suspense, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Town } from "@/components/Town";
import { ApiError, getToken, listChildren, type Child } from "@/lib/api";

/** The friends street: meet children your parents have approved, ask nearby children to be friends, send challenges. */
function FriendsStreet() {
  const id = useSearchParams().get("child");
  const router = useRouter();
  const [child, setChild] = useState<Child | null | undefined>(undefined);
  useEffect(() => {
    if (!id || !getToken("device")) { setTimeout(() => setChild(null), 0); return; }
    listChildren().then((l) => setChild(l.find((c) => c.id === id) ?? null)).catch(() => setChild(null));
  }, [id]);
  const lost = useCallback((e: unknown) => { if (e instanceof ApiError && e.status === 401) router.push("/"); }, [router]);
  if (child === undefined) return null;
  if (!child) return <main className="grid h-full place-items-center p-6 text-center"><Link href="/" className="rounded-2xl bg-blue px-8 py-4 text-xl font-semibold text-white">Pick who you are on the home screen</Link></main>;
  return <Town child={child} onLost={lost} onLeave={() => router.push(`/neighbourhood?child=${child.id}`)} />;
}

export default function Page() {
  return <Suspense fallback={null}><FriendsStreet /></Suspense>;
}
