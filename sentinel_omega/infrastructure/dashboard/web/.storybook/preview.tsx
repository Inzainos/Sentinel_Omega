import type { Preview } from "@storybook/react-vite";
import "../src/index.css";

const preview: Preview = {
  parameters: {
    actions: { argTypesRegex: "^on[A-Z].*" },
    controls: {
      matchers: {
        color: /(background|color)$/i,
        date: /Date$/i,
      },
    },
    backgrounds: {
      options: {
        deep: { name: "deep", value: "#050607" },
        panel: { name: "panel", value: "#0b0c0d" },
        card: { name: "card", value: "#111214" }
      }
    },
    layout: "centered",
  },

  globalTypes: {
    theme: {
      description: "Global theme for components",
      toolbar: {
        title: "Theme",
        icon: "circlehollow",
        items: ["dark"],
        dynamicTitle: true,
      },
    },
  },

  decorators: [
    (Story) => (
      <div className="min-h-screen bg-bg-deep text-fg-primary p-4" style={{ fontFamily: "var(--font-sans)" }}>
        <Story />
      </div>
    ),
  ],

  initialGlobals: {
    backgrounds: {
      value: "deep"
    },
    theme: "dark"
  }
};

export default preview;