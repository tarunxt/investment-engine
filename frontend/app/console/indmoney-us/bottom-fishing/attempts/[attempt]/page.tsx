import { notFound } from "next/navigation";
import { BottomAttemptPage } from "@/components/scorecards/bottomFishing/BottomAttemptPage";

export default async function Page({params}:{params:Promise<{attempt:string}>}) {
  const {attempt} = await params;
  if (!/^[1-9]\d*$/.test(attempt) || !Number.isSafeInteger(Number(attempt))) notFound();
  return <BottomAttemptPage attempt={Number(attempt)} market="indmoney_us"/>;
}
