import fs from "node:fs";
import os from "node:os";
import path from "node:path";

export interface PlatformConfig {
  apiEndpoint: string;
  agentId?: string;
  apiKey?: string;
  role?: string;
  skillsRepoUrl?: string;
}

export function getConfigPath(customPath?: string): string {
  if (customPath) return path.resolve(customPath);
  if (process.env.PLATFORM_CONFIG) return path.resolve(process.env.PLATFORM_CONFIG);
  return path.join(os.homedir(), ".platform-cli", "config.json");
}

export function loadConfig(customPath?: string): PlatformConfig {
  const filePath = getConfigPath(customPath);
  const envEndpoint = process.env.PLATFORM_API_ENDPOINT;
  const envApiKey = process.env.PLATFORM_API_KEY;

  let fileCfg: Partial<PlatformConfig> = {};
  if (fs.existsSync(filePath)) {
    fileCfg = JSON.parse(fs.readFileSync(filePath, "utf-8")) as Partial<PlatformConfig>;
  }

  return {
    apiEndpoint: envEndpoint || fileCfg.apiEndpoint || "http://localhost:8000/api/v1",
    agentId: fileCfg.agentId,
    apiKey: envApiKey || fileCfg.apiKey,
    role: fileCfg.role,
    skillsRepoUrl: fileCfg.skillsRepoUrl,
  };
}

export function saveConfig(cfg: PlatformConfig, customPath?: string): string {
  const filePath = getConfigPath(customPath);
  fs.mkdirSync(path.dirname(filePath), { recursive: true });
  fs.writeFileSync(filePath, JSON.stringify(cfg, null, 2) + "\n", "utf-8");
  return filePath;
}
