import { links } from '../router';

export function NotFoundPage() {
  return (
    <div className="text-page">
      <h1 className="display" tabIndex={-1}>
        Page not found
      </h1>
      <p>
        There is nothing at this address. <a href={links.home}>Go to the home page</a>
      </p>
    </div>
  );
}
