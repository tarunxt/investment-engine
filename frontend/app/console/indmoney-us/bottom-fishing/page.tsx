import { notFound } from "next/navigation";
import { UsBottomFishingPage } from "@/components/scorecards/bottomFishing/UsBottomFishingStrategy";

export default async function Page({searchParams}: {
  searchParams: Promise<{view?: string; record?: string; screen?: string; tab?: string}>;
}) {
  const {view, record, screen, tab} = await searchParams;
  const id = (value?: string) => typeof value === "string" && /^[1-9]\d*$/.test(value) && Number.isSafeInteger(Number(value));
  if ((record !== undefined && !id(record)) || (screen !== undefined && !id(screen))) notFound();
  return <UsBottomFishingPage view={view} record={record ? Number(record) : undefined} screenId={screen ? Number(screen) : undefined} section={tab}/>;
}
