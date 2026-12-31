import {StaffManagement} from '@swad/ui';
import {connected} from '../services/connected';
export default function StaffAccess(){return <StaffManagement client={connected}/>;}
