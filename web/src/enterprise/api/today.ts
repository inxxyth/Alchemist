import { enterpriseRequest } from "./client";
import type { TodayViewData } from "../types";

export function fetchToday(): Promise<TodayViewData> {
  return enterpriseRequest<TodayViewData>("/today");
}
