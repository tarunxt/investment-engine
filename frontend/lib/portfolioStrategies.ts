/** Strategy boards attached to each broker portfolio. */
export type PortfolioStrategy = "ogs" | "bfs";
export const portfolioStrategies: Record<"india" | "us", PortfolioStrategy[]> = {
  india: ["ogs", "bfs"],
  us: ["ogs"],
};
