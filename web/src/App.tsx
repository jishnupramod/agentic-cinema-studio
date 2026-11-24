import { Link, Route, Routes } from "react-router-dom";
import { ProjectFrame, type TabComponent } from "./components/ProjectFrame";
import Home from "./pages/Home";
import Setup from "./pages/Setup";
import NewProject from "./pages/NewProject";
import { FilmTab } from "./pages/film/FilmTab";
import { StoryTab } from "./pages/story/StoryTab";

function NotFound() {
  return (
    <div className="home">
      <h1>Not found</h1>
      <Link to="/">Back to projects</Link>
    </div>
  );
}

export default function App({ filmTab = FilmTab, storyTab = StoryTab }: { filmTab?: TabComponent; storyTab?: TabComponent }) {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/setup" element={<Setup />} />
      <Route path="/new/:kind" element={<NewProject />} />
      <Route path="/films/:name/:tab/:item?" element={<ProjectFrame kind="film" Tab={filmTab} />} />
      <Route path="/stories/:name/:tab/:item?" element={<ProjectFrame kind="story" Tab={storyTab} />} />
      <Route path="*" element={<NotFound />} />
    </Routes>
  );
}
