import { notFound } from "next/navigation";
import { BottomAttemptPage } from "@/components/scorecards/bottomFishing/BottomAttemptPage";

export default async function Page({params, searchParams}: {
  params: Promise<{attempt: string}>;
  searchParams: Promise<{tab?: string}>;
}) {
  const [{attempt}, {tab}] = await Promise.all([params, searchParams]);
  if (!/^[1-9]\d*$/.test(attempt) || !Number.isSafeInteger(Number(attempt))) notFound();
  return <BottomAttemptPage attempt={Number(attempt)} section={tab} market="indmoney_us"/>;
}
