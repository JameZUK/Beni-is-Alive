import { Link } from 'react-router';
import { Empty } from '../components/ui';

export default function NotFound() {
  return (
    <Empty icon="search" title="Page not found">
      <Link to="/">Back to Home</Link>
    </Empty>
  );
}
