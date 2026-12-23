import type { StorybookConfig } from "@storybook/react-vite";

const config: StorybookConfig = {
  stories: ["../src/**/*.mdx", "../src/**/*.stories.@(js|jsx|mjs|ts|tsx)"],
  addons: [
    "@storybook/addon-links",
    "@storybook/addon-a11y",
    "@storybook/addon-docs"
  ],

  framework: {
    name: "@storybook/react-vite",
    options: {},
  },

  // Sin telemetría: storybook manda datos de uso por defecto (2026-12-22).
  core: {
    disableTelemetry: true,
  },

  staticDirs: ["../public"],

  viteFinal: async (config) => {
    return config;
  }
};

export default config;