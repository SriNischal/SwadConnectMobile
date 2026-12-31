import {FraudSafety} from '@swad/ui';
import {connected} from '../services/connected';
export default function Safety(){return <FraudSafety client={connected} role="customer"/>;}
