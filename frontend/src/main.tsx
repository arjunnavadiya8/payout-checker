import "@fontsource/hind/400.css";
import "@fontsource/hind/500.css";
import "@fontsource/hind/600.css";
import "./index.css";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { createBrowserRouter, RouterProvider } from "react-router";
import { App, Crash, NotFound } from "./App";
import { CaseScreen, Cases } from "./screens/Cases";
import { CheckScreen, NewCheck } from "./screens/Checks";
import { ClaimScreen } from "./screens/Claim";
import { Draft } from "./screens/Draft";
import { Messages } from "./screens/Messages";
import { Overview } from "./screens/Overview";
import { Upload } from "./screens/Upload";
import { Welcome } from "./screens/Welcome";

const router = createBrowserRouter([{
  path: "/", element: <App />, errorElement: <Crash />,
  children: [
    { index: true, element: <Overview /> },
    { path: "login", element: <Welcome /> },
    { path: "upload", element: <Upload /> },
    { path: "cases", element: <Cases /> },
    { path: "cases/:id", element: <CaseScreen /> },
    { path: "messages", element: <Messages /> },
    { path: "messages/draft", element: <Draft /> },
    { path: "messages/:id", element: <ClaimScreen /> },
    { path: "messages/:id/check/:caseId", element: <NewCheck /> },
    { path: "checks/:id", element: <CheckScreen /> },
    { path: "*", element: <NotFound /> },
  ],
}]);

createRoot(document.getElementById("root")!).render(<StrictMode><RouterProvider router={router} /></StrictMode>);
