import { BottomResearchPage } from "@/components/scorecards/bottomFishing/BottomResearchPage";
import { bottomResearchRoute, type ReviewLink } from "@/components/scorecards/bottomFishing/researchModel";

export default async function Page({searchParams}: {searchParams: Promise<ReviewLink>}) {
  return <BottomResearchPage market="indmoney_us" {...bottomResearchRoute(await searchParams)}/>;
}
