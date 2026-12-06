import { forgeFonts } from "./fonts";
import LandingPage from "./landing/landing-page";

/** `/` is the FORGE landing page; Mission Control itself lives at `/mission`. */
export default function Page() {
  return <LandingPage fontClass={forgeFonts} />;
}
