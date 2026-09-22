##########
# run_analytics.py
# A module of functions that perform analytics on the run passed into the function. 
# TODO Write the analytics to use from main script
# TODO: Create a function that combines trim and get data
# TODO: Add in docstrings for functions


import pstats

import numpy as np
import matplotlib.pyplot as plt
import pandas as pd
import os
import glob
import warnings
#import cProfilepip
import pstats
import multiprocessing as mp
from tqdm import tqdm

import mainDF_management as mDF_mgmt 
import visualization #TODO: remove circular import if possible, added in specifcially for transient plot

class AnalyticWrapper:
    """Picklable wrapper for analytic functions"""
    def __init__(self, analytic_func):
        self.analytic_func = analytic_func
    
    def __call__(self, data):
        return self.analytic_func(data)
    
    @property
    def name(self):
        return self.analytic_func.__name__

_worker_mainDF = None
_worker_analytic = None

def worker_initializer(mainDF_read_data, analytic_wrapper):
    """Initialize worker process with shared data
    This function is called when each worker process starts. It sets global variables that can be accessed by the worker function.
    """
    global _worker_mainDF, _worker_analytic
    _worker_mainDF = mainDF_read_data  # Read-only copy
    _worker_analytic = analytic_wrapper


def analytics(**kwargs):
    #First see if it is a batch, to get and pass each run individually
    if 'batch_name' in kwargs and not 'run_number' in kwargs:
        mainDF = mDF_mgmt.access_mainDF()
        analytics_data = mainDF[mainDF['batch_file_name'] == kwargs['batch_name']]
        print (analytics_data)
    #TODO: implement other non batch cases

    #Get the analysis type
    analytic = kwargs['analytic']
    #Second run analytic function for each run 
    for index, row in analytics_data.iterrows():
        pblog_name = row[' pblogFilename'].strip()
        run_data = get_data(pblog_name=pblog_name, run_data_path=row['run_data_path'])
        #print(run_data)

        if row['trim']:
            trim_amount = row['trim']
            print(f'the trim amount for {pblog_name} is {trim_amount}') #Debugging
            if trim_amount > 0:
                print('trimming in greater than 0') #Debugging
                pass
            else:
                trim_amount = 200
                #(run_data[ ' Timestamp (epoch seconds)'].iloc[-1] - run_data[ ' Timestamp (epoch seconds)'].iloc[0])*0.1 ####TODO: CHANGE THIS TRIM TO BE DYNAMIC
                print('trimming in the else - is a #todo') #Debugging
        else:
            trim_amount = 200  # seconds
            warnings.warn(f"No trim amount specified for {pblog_name}. Proceeding without trimming.")

        if 'window_length' in kwargs:
            window_length = kwargs['window_length']
        else:
            window_length = 0

        #print(trim_amount)
        trimmed_data = trim(run_data, trim_amount, window_length)

        if analytic == 'sim_run_time':
            mainDF.at[index, analytic.__name__] = analytic(run_data)
            print('debugging- used run data not trimmed')
        else:
            mainDF.at[index, analytic.__name__] = analytic(trimmed_data)
        print(mainDF.at[index, analytic.__name__])
        mDF_mgmt.write_mainDF(mainDF)

        ######## HERE IS CODE TO TEMPORARILY PLOT AGAINST DIFFERENT TRIM AMOUNTS - MOVING WINDOW
        if 'transient_investigation' in kwargs and kwargs['transient_investigation'] == True: #TODO: generalize or refactor
            if kwargs['transient_investigation'] == True:
                columns = ['i', 'trimamount', 'avg_power']
                transient_data = pd.DataFrame(columns=columns) #create frame to hold transient data
                trim_amounts_step = 20
                for i in range(20):
                    trim_amount = i*trim_amounts_step
                    print(trim_amount)
                    trimmed_data = trim(run_data, trim_amount, window_length) #HERE CAN ADD WINDOW LENGTH IF NEEDED
                    analytictransient = mainDF.at[index, analytic.__name__] = analytic(trimmed_data)
                    transient_data.loc[len(transient_data)] = [i, trim_amount, analytictransient]
                visualization.transient_investigation_plot(transient_data, pblog_name, analytic, window_length)

def analytics_parallel(transient_invesigation=False, **kwargs):
    #First see if it is a batch, to get and pass each run individually
    if 'batch_name' in kwargs and not 'run_number' in kwargs:
        mainDF = mDF_mgmt.access_mainDF()
        analytics_data = mainDF[mainDF['batch_file_name'] == kwargs['batch_name']]
        print (analytics_data)
    #TODO: implement other non batch cases

    if transient_invesigation:
        raise NotImplementedError("Parallel transient investigation not implemented yet. Please run analytics function with transient_investigation=True for now rather than parallel.")
    
    #Get the analysis type and use class above to pass it
    analytic = kwargs['analytic']
    analytic_wrapper = AnalyticWrapper(analytic)

    # Prepare mainDF as read-only data for workers
    mainDF_read_data = mainDF.copy()
    
    #Start up the parallel processes and run the analytics in parallel, passing the mainDF as read only and analytic wrapper to each process
    with mp.Pool(
                processes=min(mp.cpu_count()-2), 
                #processes=4,
                initializer=worker_initializer, 
                initargs=(mainDF_read_data, analytic_wrapper) #MainDF here is read only
    ) as pool:
                results = pool.starmap(
                analytics_parallel_process, 
                analytics_data.iterrows()
        )
    
    #Now take the results returned by each process and write them back to the mainDF using the index passed in, then write the mainDF to csv
    for result in results:
        mainDF.at[result['index'], result['analytic']] = result['result']

     # Write updated mainDF once
    mDF_mgmt.write_mainDF(mainDF)
    
    print(f"\nCompleted {len(results)} runs:")
    for result in results:
        print(f"  {result['pblog']}: {result['result']:.2f} ({result['analytic']})")
    
    return results

def analytics_parallel_process(index, row):
    """
    Using global variables from initializer, calculate an analytic for a single run and return the result along with the index and analytic name to be written back to mainDF by the parent process.
    Inputs: index - index from main DF
            row - row containing information for the run (mainDF row)  
    Outputs: dictionary containing index, pblog name, analytic name, and result to be written back to mainDF by parent process
    WARNINGS: 
        - This function cannot handle window lengths other than 0
        - This function cannot handle transient investigation
        - Sim_run_time is the only analytic run on non-trimmed data. 
        - Trim amounts are set to be 10% of the total runtime if there is not a ['trim'] col in mainDF
    """
    global _worker_mainDF, _worker_analytic

    if _worker_mainDF is None or _worker_analytic is None: #Check if the parallel processs is correctly implemented and initialized
        raise RuntimeError("Worker not initialized properly")
    
    mainDF = _worker_mainDF  #Gather the necessary "arguments"
    analytic_func = _worker_analytic.analytic_func
    analytic_name = _worker_analytic.name

    pblog_name = row[' pblogFilename'].strip()
    run_data = get_data(pblog_name=pblog_name, run_data_path=row['run_data_path'])
    #print(run_data)

    if row['trim']:
        trim_amount = row['trim']
        if trim_amount > 0:
            pass
        else:
            trim_amount = 200
            #(run_data[ ' Timestamp (epoch seconds)'].iloc[-1] - run_data[ ' Timestamp (epoch seconds)'].iloc[0])*0.1 ####TODO: CHANGE THIS TRIM TO BE DYNAMIC
            #print('trimming in the else - is a #todo') #Debugging
    else:
        trim_amount = 200  # seconds
        warnings.warn(f"No trim amount specified for {pblog_name}. Proceeding without trimming.")

    window_length = 0
    trimmed_data = trim(run_data, trim_amount, window_length)

    if analytic_name == 'sim_run_time':
        result = analytic_func(run_data)
        print(f'  {pblog_name}: using untrimmed data')
    else:
        result = analytic_func(trimmed_data)
    return {
        'index': index,
        'pblog': pblog_name,
        'result': result,
        'analytic': analytic_name,
        'batch_file_name': row['batch_file_name']
    }


######## POWER FUNCTIONS ##########
def avg_tot_power(trimmed_data):
    #Calculate average total power from a run
    PC_voltage = trimmed_data[' PC Bus Voltage (V)']
    #print(PC_voltage)
    PC_batt_current = trimmed_data[' PC Battery Curr (A)']
    PC_load_current = trimmed_data[' PC Load Dump Current (A)']

    avg_total_power_list = (PC_voltage * (PC_batt_current + PC_load_current))
   # print (avg_total_power_list)
    avg_total_power = np.mean(avg_total_power_list)
    #print(avg_total_power)

    if not np.isscalar(avg_total_power): raise TypeError(f"avg_total_power must be a scalar number, got {type(avg_total_power).name}")
    else:
        return avg_total_power

def max_timestep_power(trimmed_data): #TODO change to be consistent naming
        #Calculate max instant total power from a run
    PC_voltage = trimmed_data[' PC Bus Voltage (V)']
    #print(PC_voltage)
    PC_batt_current = trimmed_data[' PC Battery Curr (A)']
    PC_load_current = trimmed_data[' PC Load Dump Current (A)']

    avg_total_power_list = (PC_voltage * (PC_batt_current + PC_load_current))
   # print (avg_total_power_list)
    max_total_power_instant = np.max(avg_total_power_list)
    #print(avg_total_power)

    if not np.isscalar(max_total_power_instant): raise TypeError(f"must be a scalar number, got {type(max_total_power_instant).name}")
    else:
        return max_total_power_instant

def max_1_sec_power(trimmed_data): #TODO change to be consistent naming
        #Calculate 1s avg power from a run
    PC_voltage = trimmed_data[' PC Bus Voltage (V)']
    PC_batt_current = trimmed_data[' PC Battery Curr (A)']
    PC_load_current = trimmed_data[' PC Load Dump Current (A)']

    combined = pd.DataFrame({
        'voltage': PC_voltage,
        'batt_current': PC_batt_current,
        'load_current': PC_load_current
    }).dropna()

    avg_total_power_list = (combined['voltage'] * (combined['batt_current'] + combined['load_current']))
    convolve = np.ones(10)
    max_1_sec_power_instant = np.max(np.convolve(avg_total_power_list, convolve, mode='valid'))/10

    if not np.isscalar(max_1_sec_power_instant): raise TypeError(f"must be a scalar number, got {type(max_1_sec_power_instant).name}")
    else:
        return max_1_sec_power_instant
def max_half_sec_power(trimmed_data): #TODO change to be consistent naming
        #Calculate half second avg power from a run
    PC_voltage = trimmed_data[' PC Bus Voltage (V)']
    PC_batt_current = trimmed_data[' PC Battery Curr (A)']
    PC_load_current = trimmed_data[' PC Load Dump Current (A)']

    combined = pd.DataFrame({
        'voltage': PC_voltage,
        'batt_current': PC_batt_current,
        'load_current': PC_load_current
    }).dropna()

    avg_total_power_list = (combined['voltage'] * (combined['batt_current'] + combined['load_current']))
    convolve = np.ones(5)
    max_half_sec_power_instant = np.max(np.convolve(avg_total_power_list, convolve, mode='valid'))/5

    if not np.isscalar(max_half_sec_power_instant): raise TypeError(f"must be a scalar number, got {type(max_half_sec_power_instant).name}")
    else:
        return max_half_sec_power_instant
######## END POWER FUNCTIONS #############################
######## START SPRING FUNCTIONS #############################
def max_spring_range(trimmed_data):
    max_spring_range = trimmed_data[' SC Range Finder (in)'].max()  #Pandas Series has method .max

    if not np.isscalar(max_spring_range): raise TypeError(f"must be a scalar number, got {type(max_spring_range).name}")
    else:
        return max_spring_range

def percentile_95_spring_range(trimmed_data):
    percentile_95_spring_range = trimmed_data[' SC Range Finder (in)'].quantile(0.95)

    if not np.isscalar(percentile_95_spring_range): raise TypeError(f"must be a scalar number, got {type(percentile_95_spring_range).name}")
    else:
        return percentile_95_spring_range

def min_spring_range(trimmed_data):
    min_spring_range = trimmed_data[' SC Range Finder (in)'].min()  #Pandas Series has method .min

    if not np.isscalar(min_spring_range): raise TypeError(f"must be a scalar number, got {type(min_spring_range).name}")
    else:
        return min_spring_range

def percentile_5_spring_range(trimmed_data):
    percentile_5_spring_range = trimmed_data[' SC Range Finder (in)'].quantile(0.05)

    if not np.isscalar(percentile_5_spring_range): raise TypeError(f"must be a scalar number, got {type(percentile_5_spring_range).name}")
    else:
        return percentile_5_spring_range

def range_spring_range(trimmed_data):
    range_spring_range = trimmed_data[' SC Range Finder (in)'].max() - trimmed_data[' SC Range Finder (in)'].min() 

    if not np.isscalar(range_spring_range): raise TypeError(f"must be a scalar number, got {type(range_spring_range).name}")
    else:
        return range_spring_range
    
def range_percentile_95_spring_range(trimmed_data):
    range_percentile_95_spring_range = trimmed_data[' SC Range Finder (in)'].quantile(0.95) - trimmed_data[' SC Range Finder (in)'].quantile(0.05)

    if not np.isscalar(range_percentile_95_spring_range): raise TypeError(f"must be a scalar number, got {type(range_percentile_95_spring_range).name}")
    else:
        return range_percentile_95_spring_range
######## END SPRING FUNCTIONS #############################

####### START LOADING FUNCTIONS ###########################
def max_PTO_load(trimmed_data):
    max_PTO_load = trimmed_data['  SC Load Cell (lbs)'].apply(pd.to_numeric, errors='coerce').max()  #Pandas Series has method .max

    if not np.isscalar(max_PTO_load): raise TypeError(f"must be a scalar number, got {type(max_PTO_load).name}")
    else:
        return max_PTO_load
    
def percentile_95_PTO_load(trimmed_data):
    percentile_95_PTO_load = trimmed_data['  SC Load Cell (lbs)'].apply(pd.to_numeric, errors='coerce').quantile(0.95)

    if not np.isscalar(percentile_95_PTO_load): raise TypeError(f"must be a scalar number, got {type(percentile_95_PTO_load).name}")
    else:
        return percentile_95_PTO_load
    
def max_diff_press(trimmed_data):
    max_diff_press = trimmed_data[' PC Diff PSI'].apply(pd.to_numeric, errors='coerce').dropna().max()  #Pandas Series has method .max

    if not np.isscalar(max_diff_press): raise TypeError(f"must be a scalar number, got {type(max_diff_press).name}")
    else:
        return max_diff_press
    
def percentile_95_diff_press(trimmed_data):
    percentile_95_diff_press = trimmed_data[' PC Diff PSI'].apply(pd.to_numeric, errors='coerce').quantile(0.95)

    if not np.isscalar(percentile_95_diff_press): raise TypeError(f"must be a scalar number, got {type(percentile_95_diff_press).name}")
    else:
        return percentile_95_diff_press
    
def max_RPM(trimmed_data):
    max_RPM = trimmed_data[' PC RPM'].apply(pd.to_numeric, errors='coerce').dropna().max()  #Pandas Series has method .max

    if not np.isscalar(max_RPM): raise TypeError(f"must be a scalar number, got {type(max_RPM).name}")
    else:
        return max_RPM
    
def percentile_95_RPM(trimmed_data):
    percentile_95_RPM = trimmed_data[' PC RPM'].apply(pd.to_numeric, errors='coerce').quantile(0.95)

    if not np.isscalar(percentile_95_RPM): raise TypeError(f"must be a scalar number, got {type(percentile_95_RPM).name}")
    else:
        return percentile_95_RPM
    
def min_RPM(trimmed_data):
    min_RPM = trimmed_data[' PC RPM'].apply(pd.to_numeric, errors='coerce').dropna().min()  #Pandas Series has method .max

    if not np.isscalar(min_RPM): raise TypeError(f"must be a scalar number, got {type(min_RPM).name}")
    else:
        return min_RPM
    
def percentile_5_RPM(trimmed_data):
    percentile_5_RPM = trimmed_data[' PC RPM'].apply(pd.to_numeric, errors='coerce').quantile(0.05)

    if not np.isscalar(percentile_5_RPM): raise TypeError(f"must be a scalar number, got {type(percentile_5_RPM).name}")
    else:
        return percentile_5_RPM
####### END LOADING FUNCTIONS ###########################

####### START UNGROUPED FUNCTIONS ###########################
# def max_HC_accel_z(trimmed_data): #TODO: " TF Accel 2"
#     max_HC_accel_z = trimmed_data[' HC Accel Z (g)'].apply(pd.to_numeric, errors='coerce').dropna().max()  #Pandas Series has method .max

#     if not np.isscalar(max_HC_accel_z): raise TypeError(f"must be a scalar number, got {type(max_HC_accel_z).name}")
#     else:
#         return max_HC_accel_z

# def percentile_95_HC_accel_z(trimmed_data):
#     percentile_95_HC_accel_z = trimmed_data[' HC Accel Z (g)'].apply(pd.to_numeric, errors='coerce').dropna().quantile(0.95)  #Pandas Series has method .max

#     if not np.isscalar(percentile_95_HC_accel_z): raise TypeError(f"must be a scalar number, got {type(percentile_95_HC_accel_z).name}")
#     else:
#         return percentile_95_HC_accel_z
# ##Not doing what I hoped atm #TODO
# def sim_run_time(run_data):  
#     start_time = run_data[' Timestamp (epoch seconds)'].iloc[0]
#     end_time = run_data[' Timestamp (epoch seconds)'].iloc[-1]
#     sim_run_time = start_time-end_time

#     if not np.isscalar(sim_run_time): raise TypeError(f"must be a scalar number, got {type(sim_run_time).name}")
#     else:
#         return sim_run_time
####### END UNGROUPED FUNCTIONS ############################

def trim(data, trim_amount, window_length=0):
    """
    Trim the data by the specified amount from start and end
    """
    start_time = data[' Timestamp (epoch seconds)'].iloc[0] #TODO:Make sure this is not an off by 1 error
    trim_start_time = start_time + trim_amount

    # Find rows where timestamp >= trim_start_time
    matching_indices = data.index[data[' Timestamp (epoch seconds)'] >= trim_start_time]

    # If no matching data (trim_start_time beyond range), trim half the data
    if len(matching_indices) == 0:
        trim_idx_start = data.index[len(data) // 2]
    else:
        trim_idx_start = matching_indices[0]

    if window_length != 0:
        trim_end_time = trim_start_time + int(window_length)
        #print('trim end time, debugging') #debugging
        trim_idx_end = data.index[data[' Timestamp (epoch seconds)'] <= trim_end_time][-1]


        print(trim_idx_start)
        print(trim_idx_end)
        return data.iloc[trim_idx_start:trim_idx_end]

    else: 
        return data.iloc[trim_idx_start:]


def get_data(feather=True, **kwargs): #deciding how to access data - batchname and run number, mainDF index, pblogname (closest to run name) ##probably use kwargs
    """
    Accessing the data using the mainDF path

    ---------
    Parameters:
        feather: bool, optional: Whether to use feather files for faster access if available, by default True
    """
    if 'run_data_path' in kwargs:
        rdp = kwargs['run_data_path']
        parts = rdp.replace('\\', '/').split('/')
        feather_key = '_'.join(parts[-5:-2])  # task_X / batch_results_TS / results_run_X_TS
        feather_dir = r"F:\MBARI\runFeathers"
        os.makedirs(feather_dir, exist_ok=True)
        feather_file = os.path.join(feather_dir, f"{feather_key}.feather")

        if feather and os.path.exists(feather_file):
            try:
                return pd.read_feather(feather_file)
            except Exception as e:
                warnings.warn(f"Corrupt feather detected for {feather_file}, rebuilding from CSV: {e}")
                os.remove(feather_file)
                # Falls through to CSV read + write below

        run_data = pd.read_csv(rdp)
        if feather:
            obj_cols = run_data.select_dtypes(include='object').columns
            run_data[obj_cols] = run_data[obj_cols].apply(pd.to_numeric, errors='coerce') #TODO: Check that this coercion is okay. 
            try:
                run_data.to_feather(feather_file)
            except Exception as e:
                warnings.warn(f"Could not write feather cache for {feather_file}: {e}")
        return run_data
    
    if 'batch_name' in kwargs and 'run_number' in kwargs:
        #get mainDF index from batch name and run number
        #TODO: implement
        pass
    elif 'mainDF_index' in kwargs:
        #get pblog name from mainDF index
        #TODO: implement
        pass
    elif 'pblog_name' in kwargs:
        #get pblog name directly
        pblog_name = kwargs['pblog_name']
    else:
        raise ValueError("Must provide either batch_name and run_number, mainDF_index, or pblog_name to access data.")    
    
    # Define the feather directory path
    feather_dir = r"F:\MBARI\runFeathers"
    # Ensure the directory exists
    os.makedirs(feather_dir, exist_ok=True)
    pblog_name_feather = pblog_name[:-6]

    if f"{pblog_name_feather}.feather" in os.listdir(feather_dir): # TODO
        run_data = pd.read_feather(f"{feather_dir}\\{pblog_name_feather}.feather")
    else:
        print(os.path.join(r"C:\Users\Alex Eagan\MREL Dropbox\Alex James Eagan\RcloneData", "**", pblog_name, "*"))
        run_data_path = glob.glob(os.path.join(r"C:\Users\Alex Eagan\MREL Dropbox\Alex James Eagan\RcloneData", "**", pblog_name, "*"), recursive=True) #TODO: change TestingData to batches
        #print(glob.glob(f"Convergence_MCWaves/*", recursive=True))
        if run_data_path:
            run_data_path = run_data_path[0]
            #print (run_data_path) #Debugging
        else:
            raise FileNotFoundError(f"{pblog_name} not found")

        run_data = pd.read_csv(run_data_path)
        if feather == True: #TODO: change to be more dynamic
           run_data.to_feather(f"{feather_dir}\\{pblog_name_feather}.feather")
            
        #run_data = run_data.str.replace("\U00002013", "-").str.replace(r'^-$', '0', regex=True).astype(float) #this line is an attempt to fix dashes converting to objects instead of floats - not working currently

    return run_data

def batch_names(**kwargs):
    if 'batch_name' in kwargs and 'run_number' not in kwargs:
        # Define keys to check in order (batch_name, batch_name2, batch_name3, etc.)
        batch_keys = [kwargs[k] for k in kwargs if k.startswith('batch_name')]
        return batch_keys
    else:
        raise ValueError("Must provide batch_name(s) without run_number to get batch names.")
    
def run_all_except(analytic, copies=False, **kwargs): #likely deprecated, re-opens pool far too often #TODO
    """Calculates the analytic given for all simulations that were previously run and recorded in the mainDF,
        Those batches explicity excluded by batch name in kwargs will not be run,
        Copies changes if there it does so for any copies. 

    Parameters
    ----------
    analytic : variable(I think?)
        _description_
    copies : bool, optional
        set to be True if you want copies to be included, by default False

    Warnings:
        - The copies parameter would not remove past the 10th copy of the same batch. 
    """    
    if 'batch_name' in kwargs and 'run_number' not in kwargs:
        # Define keys to check in order (batch_name, batch_name2, batch_name3, etc.)
        batch_keys_ex = [kwargs[k] for k in kwargs if k.startswith('batch_name')]
    else:
        batch_keys_ex = []
        pass #TODO add back in

    mainDF = mDF_mgmt.access_mainDF()
    batch_names = mainDF['batch_file_name'].unique()
    
    if not copies: #Removes all batch names that are copies - eg end in _* 
        batch_names = [batch for batch in batch_names if not any(batch.endswith(f"_{i}") for i in range(1, 10))]
    else:
        pass
    
    for batch_name in batch_names:
        if batch_name not in batch_keys_ex:
            print(f"Running analytics for batch: {batch_name}")
            analytics_parallel(batch_name=batch_name, analytic=analytic)

def run_all_except2(analytic, copies=False, include=False, coresub=8, **kwargs):
    """Calculates the analytic given for all simulations that were previously run and recorded in the mainDF,
        Those batches explicity excluded by batch name in kwargs will not be run,
        Copies changes if there it does so for any copies. 

    Parameters
    ----------
    analytic : variable(I think?)
        _description_
    copies : bool, optional
        set to be True if you want copies to be included, by default False

    Warnings:
        - The copies parameter would not remove past the 10th copy of the same batch. 
    """    
    if 'batch_name' in kwargs and 'run_number' not in kwargs:
        # Define keys to check in order (batch_name, batch_name2, batch_name3, etc.)
        batch_keys = [kwargs[k] for k in kwargs if k.startswith('batch_name')]
    else:
        batch_keys = []
        pass #TODO add back in

    mainDF = mDF_mgmt.access_mainDF()
    batch_names = mainDF['batch_file_name'].unique()
    
    if not copies: #Removes all batch names that are copies - eg end in _* 
        batch_names = [batch for batch in batch_names if not any(batch.endswith(f"_{i}") for i in range(1, 10))]
    else:
        pass
     # Filter out excluded batches upfront
    mainDF = mDF_mgmt.access_mainDF()
    if include:
        # Only include listed batches
        analytics_data = mainDF[mainDF['batch_file_name'].isin(batch_keys)]
    else:
        # Exclude listed batches (original functionality)
        analytics_data = mainDF[~mainDF['batch_file_name'].isin(batch_keys)]
        
    analytic_wrapper = AnalyticWrapper(analytic)
    
    # ONE pool for ALL data
    with mp.Pool(
        processes=(mp.cpu_count() - coresub),
        initializer=worker_initializer,
        initargs=(mainDF.copy(), analytic_wrapper)
    ) as pool:
        results = pool.starmap(
            analytics_parallel_process,
            tqdm(analytics_data.iterrows(), total=len(analytics_data), desc="Running Analytics", unit="run")
        )
    
    # Update all results at once
    for result in results:
        mainDF.at[result['index'], result['analytic']] = result['result']
    
    mDF_mgmt.write_mainDF(mainDF)
    
    # Group and print by batch
    result_df = pd.DataFrame(results)
    for batch_name in result_df['batch_file_name'].unique():
        batch_results = result_df[result_df['batch_file_name'] == batch_name]
        print(f"\nCompleted {len(batch_results)} runs for batch {batch_name}:")
        for result in batch_results.to_dict('records'):
            print(f"  {result['pblog']}: {result['result']:.2f} ({result['analytic']})")

def analytics_list():
    """
    Returns a list of all of the analytics
    ---------
    Parameters:
        None
    ---------
    Returns:
        analytics_list - lists the analytics functions that have been implemented
        date - lets know what date the list was last updated
    ---------
    Warnings:
        This requires manual updating of the list, so is not foolproof and should be validated against the set of interest
    """
    analytics_list = list(analytic_handlers().keys())
    date = "2024-06-10"
    return analytics_list, date
def analytic_handlers():
    """
    SHOULD BE KEPT AS THE SINGLE SOURCE OF ANALYTICS
    Returns a dictionary of analytic names corresponding to if the analytic should be entirely averaged or not.

    ---------
    Returns:
        analytic_compare_dict: dict, keys are analytic names, values are bools indicating whether to average the analytic for comparison or not.
    """
    analytic_compare_dict = {
        'avg_tot_power': 'avg',
        'max_timestep_power': 'max',
        'max_1_sec_power': 'max',
        'max_half_sec_power': 'max',
        'max_spring_range': 'max',
        'percentile_95_spring_range': 'summary',
        'min_spring_range': 'min',
        'percentile_5_spring_range': 'summary',
        'range_spring_range': 'max',
        'range_percentile_95_spring_range':'summary',
        'max_PTO_load': 'max',
        'percentile_95_PTO_load': 'summary',
        'max_RPM': 'max',
        'percentile_95_RPM': 'summary',
        'min_RPM': 'min',
        'percentile_5_RPM': 'summary'
    }
    return analytic_compare_dict
def run_batch_all_analytics(batch_name, **kwargs):
    """_summary_

    Parameters:
        Transient investigation: bool, default False
    """
    batch_name_here = batch_name
    transient_investigation_here = kwargs.get('transient_investigation', False)

    analytics_list_res, _ = analytics_list()
    for analytic_here in analytics_list_res:
        try:
            # Check if the function exists in the current module's globals
            if analytic_here not in globals():
                raise AttributeError(f"Function '{analytic_here}' not found in global scope.")
            
            analytic_func = globals()[analytic_here]
        except AttributeError as e:
            print(f"Error: {e}. Skipping...")
            continue
        
        analytics(batch_name=batch_name_here, analytic=analytic_func, transient_investigation=transient_investigation_here)

def resolve_hyak_batch_names(hyak_batch_names):
    """
    Given a list of HYAK parent batch names, returns the corresponding
    batch_results_XXXXX names stored in mainDF by matching against run_data_path.
    """
    mainDF = mDF_mgmt.access_mainDF()
    resolved = set()
    for hyak_name in hyak_batch_names:
        matches = mainDF[mainDF['run_data_path'].str.contains(hyak_name, na=False, regex=False)]['batch_file_name'].unique()
        resolved.update(matches)
    return list(resolved)


##################TESTING##################
def main():

    batch_names = 'batch_results_20260922085209'
    run_batch_all_analytics(batch_names)

    # batch_names = ['batch_bret_30+_37950464_20260731']
    
    # resolved_batches = resolve_hyak_batch_names(batch_names)
    # batch_kwargs = {f'batch_name{i+1 if i > 0 else ""}': name for i, name in enumerate(resolved_batches)}

    # analytics_list_res, _ = analytics_list()
    # for analytic_here in analytics_list_res:
    #     try:
    #         if analytic_here not in globals():
    #             raise AttributeError(f"Function '{analytic_here}' not found in global scope.")
    #         analytic_func = globals()[analytic_here]
    #     except AttributeError as e:
    #         print(f"Error: {e}. Skipping...")
    #         continue
    #     run_all_except2(analytic=analytic_func, include=True, coresub=16, **batch_kwargs)
    # # analytics_list_res, _ = analytics_list()
    # # for analytic_here in analytics_list_res:
    # #     try:
    # #         # Check if the function exists in the current module's globals
    # #         if analytic_here not in globals():
    # #             raise AttributeError(f"Function '{analytic_here}' not found in global scope.")
            
    # #         analytic_func = globals()[analytic_here]
    # #     except AttributeError as e:
    # #         print(f"Error: {e}. Skipping...")
    # #         continue
    # #     run_all_except2(analytic=analytic_func, include=True, coresub=16, batch_name = "batch_results_20260416144652", batch_name2 = "batch_results_20260417113624", batch_name3 = "batch_results_20260421161054", batch_name4 = "batch_results_20260424143751", batch_name5 = "batch_results_20260427134111")  # batch_name = "batch_results_20260416144652", batch_name2 = "batch_results_20260417113624", batch_name3 = "batch_results_20260421161054", batch_name4 = "batch_results_20260424143751"

    # # #analytics(batch_name="batch_results_20260421161054", analytic=avg_tot_power, transient_investigation=False)

    # # batch_list = ["batch_results_20260424143751", "batch_results_20260427134111"]
    # # for batch in batch_list:
    # #     run_batch_all_analytics(batch_name=batch)
    # #run_all_except2(analytic=avg_tot_power, include=True, coresub=16, batch_name = "batch_results_20260416144652", batch_name2 = "batch_results_20260417113624", batch_name3 = "batch_results_20260421161054", batch_name4 = "batch_results_20260424143751", batch_name5 = "batch_results_20260427134111")  # batch_name = "batch_results_20260416144652", batch_name2 = "batch_results_20260417113624", batch_name3 = "batch_results_20260421161054", batch_name4 = "batch_results_20260424143751"


    # analytics_list_res, _ = analytics_list()
    # for analytic_here in analytics_list_res:
    #     try:
    #         # Check if the function exists in the current module's globals
    #         if analytic_here not in globals():
    #             raise AttributeError(f"Function '{analytic_here}' not found in global scope.")
        
    #         analytic_func = globals()[analytic_here]
    #     except AttributeError as e:
    #         print(f"Error: {e}. Skipping...")
    #         continue
    #     run_all_except2(analytic=analytic_func, include=True, coresub=16, batch_name = 'batch_results_20260518185853')


##################DONE TESTING##################

if __name__ == '__main__':
    main()