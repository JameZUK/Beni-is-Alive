import { CommandButton } from '../../components/Command';
import { ParamTable } from '../../components/ParamTable';
import { QuickForm } from '../../components/QuickForm';
import { Card, PageHead } from '../../components/ui';
import { build, CMD } from '../../lib/commands';

export default function ParametersPage() {
  return (
    <div>
      <PageHead title="Parameters" sub="Beni's id-addressed parameters. Name rows as you learn what they do; names stay on this device." />
      <div className="stack">
        <Card title="Mode parameters" sub="parameter/query · parameter/update — {modeType, paramId} → float">
          <ParamTable queryPath={CMD.paramQuery} updatePath={CMD.paramUpdate} keyFields={['modeType', 'paramId']} storageKey="beni.params.mode" />
        </Card>
        <div className="grid-2">
          <Card title="Get system parameter" sub="common/get_parameter — {category, parameterId} → typed bytes">
            <QuickForm path={CMD.getParameter} label="Get parameter" submitLabel="Get" />
          </Card>
          <Card title="Set system parameter" sub="common/set_parameter — type/len/value must match what get returns">
            <QuickForm path={CMD.setParameter} label="Set parameter" submitLabel="Set" />
          </Card>
        </div>
        <Card title="Clock" sub="time/correction">
          <div className="row wrap">
            <CommandButton path={CMD.timeCorrection} data={(f) => build.timeSync(f)} label="Sync Beni's clock to this device" className="btn primary" icon="history" />
            <span className="small dim">Sends this device's time (epoch ms) and the one-way link latency, as the app does.</span>
          </div>
        </Card>
      </div>
    </div>
  );
}
