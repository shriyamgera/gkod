import { links } from '../router';

export function Footer() {
  return (
    <footer className="site-footer">
      <span>Free software, GPL-3.0-or-later</span>
      <a href={links.notices}>Third-party notices</a>
    </footer>
  );
}
