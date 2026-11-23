/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{js,jsx}"],
  theme: {
    extend: {
      colors: {
        ink: {
          950: "#08080a",
          900: "#0e0e12",
          800: "#15151b",
          700: "#22222b",
          600: "#33333f",
        },
        bone: {
          50: "#fbf9f4",
          100: "#f3efe6",
          200: "#e4ddcf",
          400: "#b8ae9b",
          500: "#8f8778",
        },
        gold: {
          900: "#5c4110",
          700: "#8a6218",
          500: "#c8973c",
          400: "#dcae55",
          300: "#ecC783",
        },
      },
      boxShadow: {
        lift: "0 24px 60px -30px rgba(0,0,0,0.9)",
      },
    },
  },
  plugins: [],
};